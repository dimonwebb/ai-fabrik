from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent_factory import run_factory
from app.config import get_settings
from app.documents import chunk_text, extract_text
from app.gitlab_delivery import deliver_to_gitlab
from app.models import (
    AgentRun,
    RunArtifact,
    RunDocument,
    RunEvent,
    RunQuestion,
    SkillSetting,
    TaskAssignment,
    TeamMember,
    WorkerReportRow,
)
from app.skills.registry import load_skill_definitions
from app.skills.runtime import get_skill, send_telegram_notification
from app.workspace import run_commands, upload_path, workspace_path, write_text_file


def create_run(session: Session, user_task: str, model: str, max_iterations: int, self_mode: bool = False) -> AgentRun:
    run = AgentRun(
        user_task=user_task,
        status="queued",
        model=model,
        max_iterations=max_iterations,
        self_mode=self_mode,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


def get_run(session: Session, run_id: str) -> AgentRun | None:
    return session.get(AgentRun, run_id)


def list_runs(session: Session, limit: int = 50) -> list[AgentRun]:
    stmt = select(AgentRun).order_by(AgentRun.created_at.desc()).limit(limit)
    return list(session.scalars(stmt))


def ensure_skill_defaults(session: Session) -> None:
    settings = get_settings()
    definitions = load_skill_definitions()
    existing = {item.name: item for item in session.scalars(select(SkillSetting)).all()}

    changed = False
    for definition in definitions:
        name = definition["name"]
        config_schema = definition.get("config_schema", {})
        if name == "gitlab_delivery":
            config_schema = {
                **config_schema,
                "api_url": settings.gitlab_api_url or config_schema.get("api_url", ""),
                "private_token": settings.gitlab_private_token or config_schema.get("private_token", ""),
                "project_id": settings.gitlab_project_id or config_schema.get("project_id", ""),
            }
        if name not in existing:
            session.add(
                SkillSetting(
                    name=name,
                    enabled=bool(definition.get("default_enabled", False)),
                    config=config_schema,
                )
            )
            changed = True
        elif name == "gitlab_delivery":
            current = existing[name]
            merged = dict(current.config or {})
            # Sync from env only when value provided, so web overrides are preserved.
            if settings.gitlab_api_url:
                merged["api_url"] = settings.gitlab_api_url
            if settings.gitlab_private_token:
                merged["private_token"] = settings.gitlab_private_token
            if settings.gitlab_project_id:
                merged["project_id"] = settings.gitlab_project_id
            if merged != (current.config or {}):
                current.config = merged
                current.updated_at = datetime.utcnow()
                changed = True

    if changed:
        session.commit()


def get_skills_effective(session: Session) -> list[dict[str, Any]]:
    ensure_skill_defaults(session)

    settings = {row.name: row for row in session.scalars(select(SkillSetting)).all()}

    effective = []
    for definition in load_skill_definitions():
        row = settings.get(definition["name"])
        if row is None:
            continue
        effective.append(
            {
                "name": definition["name"],
                "title": definition.get("title", definition["name"]),
                "description": definition.get("description", ""),
                "prompt_hint": definition.get("prompt_hint", ""),
                "enabled": bool(row.enabled),
                "config": row.config or {},
            }
        )
    return effective


def update_skill_setting(session: Session, name: str, enabled: bool, config: dict[str, Any]) -> SkillSetting:
    ensure_skill_defaults(session)
    setting = session.get(SkillSetting, name)
    if setting is None:
        setting = SkillSetting(name=name, enabled=enabled, config=config)
        session.add(setting)
    else:
        setting.enabled = enabled
        setting.config = config
        setting.updated_at = datetime.utcnow()

    session.commit()
    session.refresh(setting)
    return setting


def save_uploaded_document(
    session: Session,
    run_id: str,
    filename: str,
    content_type: str | None,
    file_bytes: bytes,
) -> RunDocument:
    path = upload_path(run_id) / filename
    path.write_bytes(file_bytes)
    extracted = extract_text(path)

    row = RunDocument(
        run_id=run_id,
        filename=filename,
        content_type=content_type,
        storage_path=str(path),
        extracted_text=extracted,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def build_run_context(session: Session, run: AgentRun) -> tuple[str, list[str]]:
    docs = sorted(run.documents, key=lambda d: d.id)
    questions = sorted(run.questions, key=lambda q: q.id)

    doc_sections: list[str] = []
    chunks: list[str] = []
    for doc in docs:
        text = (doc.extracted_text or "").strip()
        preview = text[:1200] if text else "[empty]"
        doc_sections.append(f"Doc: {doc.filename}\n{preview}")
        chunks.extend(chunk_text(text))

    answered = [q for q in questions if q.answer_text]
    qa_block = "\n".join(
        f"Q: {q.question_text}\nA: {q.answer_text}" for q in answered
    )

    context_note = "\n\n".join(
        section for section in [
            "# Documents\n" + "\n\n".join(doc_sections) if doc_sections else "",
            "# Answers\n" + qa_block if qa_block else "",
        ]
        if section
    )
    return context_note, chunks


def upsert_questions(session: Session, run: AgentRun, questions: list[dict[str, Any]]) -> None:
    existing = {q.question_id: q for q in run.questions}
    for item in questions:
        qid = str(item.get("question_id", "")).strip()
        if not qid:
            continue
        current = existing.get(qid)
        if current is None:
            session.add(
                RunQuestion(
                    run_id=run.id,
                    question_id=qid,
                    question_text=str(item.get("question_text", "")).strip() or "Уточняющий вопрос",
                    rationale=str(item.get("rationale", "")).strip() or None,
                    status="open",
                )
            )
        else:
            current.question_text = str(item.get("question_text", current.question_text))
            current.rationale = str(item.get("rationale", current.rationale or "")) or None
            if current.answer_text:
                current.status = "answered"
            else:
                current.status = "open"
    session.commit()


def answer_question(session: Session, run_id: str, question_id: str, answer_text: str) -> RunQuestion:
    run = session.get(AgentRun, run_id)
    if run is None:
        raise ValueError("run not found")
    question = session.scalar(
        select(RunQuestion).where(RunQuestion.run_id == run_id, RunQuestion.question_id == question_id)
    )
    if question is None:
        raise ValueError("question not found")

    question.answer_text = answer_text
    question.status = "answered"
    question.answered_at = datetime.utcnow()
    session.commit()
    session.refresh(question)
    return question


def _workspace_for_run(run: AgentRun, skills: list[dict[str, Any]]) -> Path:
    self_skill = get_skill(skills, "self_refactor")
    if run.self_mode and self_skill and bool((self_skill.get("config") or {}).get("allow_self_mode", False)):
        repo_path = str((self_skill.get("config") or {}).get("repo_path", "/app"))
        return Path(repo_path)
    return workspace_path(run.id)


def _collect_worker_artifacts(reports: list[dict[str, Any]]) -> tuple[list[dict], list[str]]:
    file_changes: list[dict] = []
    commands: list[str] = []
    for report in reports:
        file_changes.extend(report.get("file_changes", []) or [])
        commands.extend(report.get("commands", []) or [])
    return file_changes, commands


def _persist_artifact(session: Session, run_id: str, artifact_type: str, path: str | None = None, payload: dict | None = None):
    session.add(
        RunArtifact(
            run_id=run_id,
            artifact_type=artifact_type,
            path=path,
            payload=payload,
        )
    )
    session.commit()


def process_run(session: Session, run_id: str) -> None:
    run = session.get(AgentRun, run_id)
    if run is None:
        raise ValueError(f"Run {run_id} not found")

    active_skills = get_skills_effective(session)
    gitlab_skill = get_skill(active_skills, "gitlab_delivery")
    self_refactor_skill = get_skill(active_skills, "self_refactor")

    if run.self_mode:
        allow_self = bool((self_refactor_skill or {}).get("config", {}).get("allow_self_mode", False))
        has_gitlab = bool(gitlab_skill and (gitlab_skill.get("config") or {}).get("project_id"))
        if not allow_self or not has_gitlab:
            run.status = "waiting_for_info"
            run.pm_decision = "needs_info"
            run.pm_summary = (
                "Self-mode требует: 1) skill self_refactor с allow_self_mode=true; "
                "2) skill gitlab_delivery с настроенными api_url/private_token/project_id."
            )
            session.add(
                RunQuestion(
                    run_id=run.id,
                    question_id="Q_SELF_1",
                    question_text="Подтвердите self_mode и настройте skills self_refactor/gitlab_delivery для безопасного обновления фабрики через GitLab.",
                    rationale="Без этого нельзя выполнять self-update с автопередеплоем.",
                    status="open",
                )
            )
            run.finished_at = datetime.utcnow()
            session.commit()
            return

    run.status = "running"
    run.started_at = datetime.utcnow()
    run.skills_snapshot = active_skills
    run.error = None
    run.prompt_tokens = 0
    run.completion_tokens = 0
    run.total_tokens = 0
    session.commit()

    context_note, chunks = build_run_context(session, run)
    workspace = _workspace_for_run(run, active_skills)
    run.workspace_path = str(workspace)
    session.commit()

    sequence = max((event.sequence for event in run.events), default=0)

    def on_event(node_name: str, iteration: int, payload: dict[str, Any]) -> None:
        nonlocal sequence
        sequence += 1

        event = RunEvent(
            run_id=run_id,
            sequence=sequence,
            node_name=node_name,
            iteration=iteration,
            payload=payload,
        )
        session.add(event)

        if node_name == "pm_plan":
            run.objective = payload.get("objective")
            for worker in payload.get("team_spec", []):
                session.add(
                    TeamMember(
                        run_id=run_id,
                        worker_id=worker.get("worker_id", "unknown"),
                        role=worker.get("role", "unknown"),
                        seniority=worker.get("seniority", "unknown"),
                        skills=worker.get("skills", []),
                        responsibility=worker.get("responsibility", ""),
                    )
                )

        if node_name == "dispatch":
            for assignment in payload.get("assignments", []):
                session.add(
                    TaskAssignment(
                        run_id=run_id,
                        iteration=iteration,
                        task_id=assignment.get("task_id", ""),
                        worker_id=assignment.get("worker_id", ""),
                        instruction=assignment.get("instruction", ""),
                        done_criteria=assignment.get("done_criteria", ""),
                    )
                )

        if node_name == "execute_workers":
            for report in payload.get("new_reports", []):
                session.add(
                    WorkerReportRow(
                        run_id=run_id,
                        iteration=iteration,
                        task_id=report.get("task_id", ""),
                        worker_id=report.get("worker_id", ""),
                        status=report.get("status", "unknown"),
                        result=report.get("result", ""),
                        risks=report.get("risks", []),
                        next_steps=report.get("next_steps", []),
                        file_changes=report.get("file_changes", []),
                        commands=report.get("commands", []),
                    )
                )

        if node_name == "pm_review":
            run.pm_summary = payload.get("pm_summary")
            run.pm_decision = payload.get("pm_decision")

        session.commit()

    try:
        final_state = run_factory(
            task=run.user_task,
            model=run.model,
            max_iterations=run.max_iterations,
            on_event=on_event,
            skills=active_skills,
            context_note=context_note,
            knowledge_chunks=chunks,
        )
        token_usage = final_state.get("token_usage") or {}
        run.prompt_tokens = int(token_usage.get("prompt_tokens", 0))
        run.completion_tokens = int(token_usage.get("completion_tokens", 0))
        run.total_tokens = int(token_usage.get("total_tokens", run.prompt_tokens + run.completion_tokens))

        has_needs_info_report = any(
            str(item.get("status", "")).lower() == "needs_info"
            for item in final_state.get("reports", [])
        )
        has_questions = bool(final_state.get("questions"))
        if has_needs_info_report or has_questions:
            final_state["pm_decision"] = "needs_info"

        # Persist questions and stop for user input.
        if final_state.get("pm_decision") == "needs_info":
            upsert_questions(session, run, final_state.get("questions", []))
            run.status = "waiting_for_info"
            run.final_state = final_state
            run.finished_at = datetime.utcnow()
            session.commit()
            send_telegram_notification(
                active_skills,
                f"Fabrik run needs info\nID: {run.id}\nQuestions: {len(final_state.get('questions', []))}",
            )
            return

        # Apply file changes + run commands in workspace.
        file_changes, commands = _collect_worker_artifacts(final_state.get("reports", []))
        applied = []
        for item in file_changes:
            path = write_text_file(workspace, str(item.get("path", "artifact.txt")), str(item.get("content", "")))
            applied.append(path.as_posix())
            _persist_artifact(session, run.id, "file_change", path=path.as_posix())

        devops_skill = get_skill(active_skills, "devops_pipeline")
        cmd_results: list[dict] = []
        if devops_skill and bool((devops_skill.get("config") or {}).get("enabled_for_all_runs", True)):
            cfg = devops_skill.get("config") or {}
            max_commands = int(cfg.get("max_commands", 8))
            timeout_sec = int(cfg.get("command_timeout_sec", 180))
            cmd_results = run_commands(workspace, commands[:max_commands], timeout_sec=timeout_sec)
            _persist_artifact(session, run.id, "build_log", payload={"results": cmd_results})

        # Save final state artifact files.
        write_text_file(workspace, "fabrik/final_state.json", json.dumps(final_state, ensure_ascii=False, indent=2))
        write_text_file(workspace, "fabrik/summary.md", run.pm_summary or "")

        gitlab_result = None
        if gitlab_skill:
            gitlab_result = deliver_to_gitlab(
                gitlab_skill.get("config") or {},
                workspace=workspace,
                run_id=run.id,
            )
            _persist_artifact(session, run.id, "gitlab_delivery", payload=gitlab_result)

        run.status = "completed"
        run.objective = final_state.get("objective")
        run.pm_summary = final_state.get("pm_summary")
        run.pm_decision = final_state.get("pm_decision")
        run.final_state = final_state
        run.finished_at = datetime.utcnow()
        session.commit()

        send_telegram_notification(
            active_skills,
            (
                f"Fabrik run completed\nID: {run.id}\nStatus: {run.status}\n"
                f"Summary: {run.pm_summary or '-'}\n"
                f"Applied files: {len(applied)}\nBuild commands: {len(cmd_results)}"
            ),
        )
    except Exception as exc:  # noqa: BLE001
        run.status = "failed"
        run.error = str(exc)
        run.finished_at = datetime.utcnow()
        session.commit()

        send_telegram_notification(
            active_skills,
            f"Fabrik run failed\nID: {run.id}\nError: {run.error}",
        )
        raise
