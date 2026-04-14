from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from app.celery_app import celery
from app.config import get_settings
from app.database import SessionLocal, get_db_session
from app.migrations import run_migrations
from app.models import AgentRun, SkillSetting
from app.services import (
    answer_question,
    create_run,
    ensure_skill_defaults,
    get_run,
    get_skills_effective,
    list_runs,
    save_uploaded_document,
    update_skill_setting,
)

app = FastAPI(title="Fabrik Agent Factory", version="2.0.0")
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _run_to_dict(run: AgentRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "user_task": run.user_task,
        "status": run.status,
        "model": run.model,
        "max_iterations": run.max_iterations,
        "self_mode": run.self_mode,
        "workspace_path": run.workspace_path,
        "prompt_tokens": run.prompt_tokens,
        "completion_tokens": run.completion_tokens,
        "total_tokens": run.total_tokens,
        "objective": run.objective,
        "pm_summary": run.pm_summary,
        "pm_decision": run.pm_decision,
        "skills_snapshot": run.skills_snapshot,
        "error": run.error,
        "celery_task_id": run.celery_task_id,
        "created_at": _iso(run.created_at),
        "started_at": _iso(run.started_at),
        "finished_at": _iso(run.finished_at),
    }


@app.on_event("startup")
def on_startup() -> None:
    run_migrations()
    session = SessionLocal()
    try:
        ensure_skill_defaults(session)
    finally:
        session.close()


@app.get("/")
def dashboard(request: Request, db: Session = Depends(get_db_session)):
    runs = list_runs(db, limit=30)
    settings = get_settings()
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "runs": runs,
            "default_model": settings.openai_model,
            "default_iterations": settings.max_pm_iterations,
        },
    )


@app.get("/skills")
def skills_page(request: Request, db: Session = Depends(get_db_session)):
    skills = get_skills_effective(db)
    return templates.TemplateResponse(request=request, name="skills.html", context={"skills": skills})


@app.post("/skills/{skill_name}")
def update_skill_form(
    skill_name: str,
    enabled: str | None = Form(default=None),
    config_json: str = Form(default="{}"),
    db: Session = Depends(get_db_session),
):
    try:
        config = json.loads(config_json or "{}")
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON config: {exc}") from exc

    update_skill_setting(db, name=skill_name, enabled=enabled == "on", config=config)
    return RedirectResponse(url="/skills", status_code=303)


@app.get("/runs/{run_id}")
def run_page(run_id: str, request: Request, db: Session = Depends(get_db_session)):
    run = get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return templates.TemplateResponse(request=request, name="run.html", context={"run": run})


@app.post("/runs")
async def create_run_form(
    task: str = Form(...),
    model: str = Form(...),
    max_iterations: int = Form(...),
    self_mode: str | None = Form(default=None),
    files: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db_session),
):
    run = create_run(
        db,
        user_task=task,
        model=model,
        max_iterations=max_iterations,
        self_mode=self_mode == "on",
    )

    for uploaded in files:
        content = await uploaded.read()
        if not content:
            continue
        save_uploaded_document(
            db,
            run_id=run.id,
            filename=uploaded.filename or "attachment.bin",
            content_type=uploaded.content_type,
            file_bytes=content,
        )

    async_result = celery.send_task("tasks.process_run", args=[run.id])
    run.celery_task_id = async_result.id
    db.commit()
    return RedirectResponse(url=f"/runs/{run.id}", status_code=303)


@app.post("/runs/{run_id}/questions/{question_id}")
def answer_question_form(
    run_id: str,
    question_id: str,
    answer_text: str = Form(...),
    db: Session = Depends(get_db_session),
):
    answer_question(db, run_id=run_id, question_id=question_id, answer_text=answer_text)

    run = get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")

    run.status = "queued"
    db.commit()

    async_result = celery.send_task("tasks.process_run", args=[run.id])
    run.celery_task_id = async_result.id
    db.commit()
    return RedirectResponse(url=f"/runs/{run.id}", status_code=303)


@app.post("/api/runs")
async def create_run_api(
    task: str = Form(...),
    model: str = Form(...),
    max_iterations: int = Form(...),
    self_mode: bool = Form(default=False),
    files: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db_session),
):
    run = create_run(db, user_task=task, model=model, max_iterations=max_iterations, self_mode=self_mode)
    for uploaded in files:
        content = await uploaded.read()
        if not content:
            continue
        save_uploaded_document(
            db,
            run_id=run.id,
            filename=uploaded.filename or "attachment.bin",
            content_type=uploaded.content_type,
            file_bytes=content,
        )

    async_result = celery.send_task("tasks.process_run", args=[run.id])
    run.celery_task_id = async_result.id
    db.commit()
    return JSONResponse({"run": _run_to_dict(run)})


@app.get("/api/runs")
def runs_api(db: Session = Depends(get_db_session)):
    runs = list_runs(db, limit=100)
    return {"runs": [_run_to_dict(run) for run in runs]}


@app.get("/api/runs/{run_id}")
def run_api(run_id: str, db: Session = Depends(get_db_session)):
    run = get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")

    events = [
        {
            "sequence": event.sequence,
            "node_name": event.node_name,
            "iteration": event.iteration,
            "payload": event.payload,
            "created_at": _iso(event.created_at),
        }
        for event in sorted(run.events, key=lambda item: item.sequence)
    ]

    members = [
        {
            "worker_id": item.worker_id,
            "role": item.role,
            "seniority": item.seniority,
            "skills": item.skills,
            "responsibility": item.responsibility,
        }
        for item in run.team_members
    ]

    assignments = [
        {
            "iteration": item.iteration,
            "task_id": item.task_id,
            "worker_id": item.worker_id,
            "instruction": item.instruction,
            "done_criteria": item.done_criteria,
            "created_at": _iso(item.created_at),
        }
        for item in sorted(run.assignments, key=lambda x: x.id)
    ]

    reports = [
        {
            "iteration": item.iteration,
            "task_id": item.task_id,
            "worker_id": item.worker_id,
            "status": item.status,
            "result": item.result,
            "risks": item.risks,
            "next_steps": item.next_steps,
            "file_changes": item.file_changes,
            "commands": item.commands,
            "created_at": _iso(item.created_at),
        }
        for item in sorted(run.reports, key=lambda x: x.id)
    ]

    docs = [
        {
            "id": d.id,
            "filename": d.filename,
            "content_type": d.content_type,
            "storage_path": d.storage_path,
            "created_at": _iso(d.created_at),
            "preview": (d.extracted_text or "")[:500],
        }
        for d in sorted(run.documents, key=lambda x: x.id)
    ]

    questions = [
        {
            "question_id": q.question_id,
            "question_text": q.question_text,
            "rationale": q.rationale,
            "answer_text": q.answer_text,
            "status": q.status,
            "created_at": _iso(q.created_at),
            "answered_at": _iso(q.answered_at),
        }
        for q in sorted(run.questions, key=lambda x: x.id)
    ]

    artifacts = [
        {
            "artifact_type": a.artifact_type,
            "path": a.path,
            "payload": a.payload,
            "created_at": _iso(a.created_at),
        }
        for a in sorted(run.artifacts, key=lambda x: x.id)
    ]

    return {
        "run": _run_to_dict(run),
        "team_members": members,
        "assignments": assignments,
        "reports": reports,
        "events": events,
        "documents": docs,
        "questions": questions,
        "artifacts": artifacts,
        "final_state": run.final_state,
    }


@app.get("/api/runs/{run_id}/documents/{doc_id}")
def run_document_api(run_id: str, doc_id: int, db: Session = Depends(get_db_session)):
    run = get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    row = next((d for d in run.documents if d.id == doc_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="Document not found")

    return {
        "id": row.id,
        "filename": row.filename,
        "content_type": row.content_type,
        "text": row.extracted_text or "",
        "storage_path": row.storage_path,
    }


@app.get("/api/skills")
def skills_api(db: Session = Depends(get_db_session)):
    return {"skills": get_skills_effective(db)}


@app.post("/api/skills/{skill_name}")
def update_skill_api(skill_name: str, payload: dict[str, Any], db: Session = Depends(get_db_session)):
    enabled = bool(payload.get("enabled", False))
    config = payload.get("config") or {}
    if not isinstance(config, dict):
        raise HTTPException(status_code=400, detail="config must be object")

    updated = update_skill_setting(db, name=skill_name, enabled=enabled, config=config)
    return {
        "name": updated.name,
        "enabled": updated.enabled,
        "config": updated.config,
        "updated_at": _iso(updated.updated_at),
    }


@app.get("/api/skills/raw")
def skills_raw_api(db: Session = Depends(get_db_session)):
    settings = db.query(SkillSetting).all()
    return {
        "skills": [
            {
                "name": item.name,
                "enabled": item.enabled,
                "config": item.config,
                "updated_at": _iso(item.updated_at),
            }
            for item in settings
        ]
    }
