from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Literal, TypedDict

from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.documents import rank_chunks
from app.skills.runtime import image_analysis_context, summarize_skill_context, web_search_context


class WorkerSpec(BaseModel):
    worker_id: str = Field(description="Уникальный ID сотрудника")
    role: str = Field(description="Роль: developer, analyst, tester, devops, ...")
    seniority: str = Field(description="Уровень: junior/middle/senior")
    skills: List[str] = Field(default_factory=list, description="Ключевые навыки")
    responsibility: str = Field(description="Зона ответственности")


class TaskItem(BaseModel):
    task_id: str
    title: str
    description: str
    expected_output: str
    priority: int = Field(default=3, ge=1, le=5)


class TeamPlan(BaseModel):
    objective: str
    workers: List[WorkerSpec]
    initial_tasks: List[TaskItem]


class Assignment(BaseModel):
    task_id: str
    worker_id: str
    instruction: str
    done_criteria: str


class DispatchPlan(BaseModel):
    assignments: List[Assignment]


class FileChange(BaseModel):
    path: str
    content: str


class WorkerReport(BaseModel):
    task_id: str
    worker_id: str
    status: Literal["done", "blocked", "needs_info"]
    result: str
    risks: List[str] = Field(default_factory=list)
    next_steps: List[str] = Field(default_factory=list)
    file_changes: List[FileChange] = Field(default_factory=list)
    commands: List[str] = Field(default_factory=list)


class ClarificationQuestion(BaseModel):
    question_id: str
    question_text: str
    rationale: str


class PMDecision(BaseModel):
    decision: Literal["continue", "complete", "needs_info"]
    summary: str
    reason: str
    next_tasks: List[TaskItem] = Field(default_factory=list)
    questions: List[ClarificationQuestion] = Field(default_factory=list)


class FactoryState(TypedDict):
    user_task: str
    objective: str
    team_spec: List[Dict[str, Any]]
    pending_tasks: List[Dict[str, Any]]
    assignments: List[Dict[str, Any]]
    reports: List[Dict[str, Any]]
    pm_summary: str
    pm_decision: Literal["continue", "complete", "needs_info"]
    iteration: int
    questions: List[Dict[str, Any]]
    token_usage: Dict[str, int]


EventCallback = Callable[[str, int, Dict[str, Any]], None]


def _json_dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def _merge_usage(current: Dict[str, int], delta: Dict[str, int]) -> Dict[str, int]:
    result = dict(current or {})
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        result[key] = int(result.get(key, 0)) + int(delta.get(key, 0))
    return result


def _extract_usage(raw: Any) -> Dict[str, int]:
    if raw is None:
        return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}

    usage = {}
    if hasattr(raw, "usage_metadata") and isinstance(raw.usage_metadata, dict):
        usage = raw.usage_metadata
        prompt = int(usage.get("input_tokens", 0))
        completion = int(usage.get("output_tokens", 0))
        total = int(usage.get("total_tokens", prompt + completion))
        return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}

    if hasattr(raw, "response_metadata") and isinstance(raw.response_metadata, dict):
        token_usage = raw.response_metadata.get("token_usage") or {}
        prompt = int(token_usage.get("prompt_tokens", 0))
        completion = int(token_usage.get("completion_tokens", 0))
        total = int(token_usage.get("total_tokens", prompt + completion))
        return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": total}

    return {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}


def build_graph(
    model_name: str,
    max_iterations: int = 4,
    on_event: EventCallback | None = None,
    skills: list[dict[str, Any]] | None = None,
    context_note: str = "",
    knowledge_chunks: list[str] | None = None,
):
    llm = ChatOpenAI(model=model_name, temperature=0.2)
    skills = skills or []
    skills_text = summarize_skill_context(skills)
    knowledge_chunks = knowledge_chunks or []

    def emit(node_name: str, iteration: int, payload: Dict[str, Any]) -> None:
        if on_event is not None:
            on_event(node_name, iteration, payload)

    def pm_plan_node(state: FactoryState) -> Dict[str, Any]:
        planner = llm.with_structured_output(TeamPlan, include_raw=True)
        prompt = (
            "Ты PM-оркестратор AI-команды разработки. "
            "Сформируй команду под задачу: сам выбери количество людей и роли. "
            "Обязательно включай только релевантные роли. "
            "Сгенерируй стартовый backlog задач.\n\n"
            f"Подключенные навыки:\n{skills_text}\n\n"
            f"Контекст из документов/ответов:\n{context_note or '[none]'}\n\n"
            f"Задача пользователя:\n{state['user_task']}\n\n"
            "Правила:\n"
            "1) Обязательно покрыть: analyst, developer, tester; добавляй devops при необходимости сборки/деплоя.\n"
            "2) Task ID формата T1, T2...\n"
            "3) expected_output должен быть измеримым.\n"
            "4) priority: 1 (высокий) - 5 (низкий)."
        )
        invoke_result = planner.invoke(prompt)
        plan = invoke_result["parsed"]
        usage = _extract_usage(invoke_result.get("raw"))
        result = {
            "objective": plan.objective,
            "team_spec": [w.model_dump() for w in plan.workers],
            "pending_tasks": [t.model_dump() for t in plan.initial_tasks],
            "assignments": [],
            "reports": [],
            "questions": [],
            "pm_summary": "Команда и стартовый план сформированы.",
            "pm_decision": "continue",
            "iteration": 0,
            "token_usage": _merge_usage(state.get("token_usage", {}), usage),
        }
        emit("pm_plan", 0, result)
        return result

    def dispatch_node(state: FactoryState) -> Dict[str, Any]:
        if not state["pending_tasks"]:
            result = {"assignments": [], "token_usage": state.get("token_usage", {})}
            emit("dispatch", state["iteration"], result)
            return result

        dispatcher = llm.with_structured_output(DispatchPlan, include_raw=True)
        prompt = (
            "Ты PM. Распредели backlog задач по сотрудникам. "
            "Одна задача -> один ответственный.\n\n"
            f"Подключенные навыки:\n{skills_text}\n\n"
            f"Контекст:\n{context_note or '[none]'}\n\n"
            f"Сотрудники:\n{_json_dump(state['team_spec'])}\n\n"
            f"Backlog:\n{_json_dump(state['pending_tasks'])}\n\n"
            "Верни assignments с четкой instruction и done_criteria."
        )
        invoke_result = dispatcher.invoke(prompt)
        dispatch = invoke_result["parsed"]
        usage = _extract_usage(invoke_result.get("raw"))
        result = {
            "assignments": [a.model_dump() for a in dispatch.assignments],
            "pending_tasks": [],
            "token_usage": _merge_usage(state.get("token_usage", {}), usage),
        }
        emit("dispatch", state["iteration"], result)
        return result

    def execute_workers_node(state: FactoryState) -> Dict[str, Any]:
        current_reports = list(state["reports"])
        new_reports: List[Dict[str, Any]] = []
        workers = {w["worker_id"]: w for w in state["team_spec"]}

        for assignment in state["assignments"]:
            worker = workers.get(assignment["worker_id"])
            if not worker:
                report = WorkerReport(
                    task_id=assignment["task_id"],
                    worker_id=assignment["worker_id"],
                    status="blocked",
                    result="Сотрудник не найден в team_spec.",
                    risks=["Неконсистентный worker_id в assignments"],
                    next_steps=["Перераспределить задачу"],
                ).model_dump()
                new_reports.append(report)
                current_reports.append(report)
                continue

            search_context = web_search_context(
                query=f"{state['objective']} {assignment['instruction']}",
                skills=skills,
            )
            image_context = image_analysis_context(
                source_text=f"{state['user_task']}\n{assignment['instruction']}",
                skills=skills,
                fallback_model=model_name,
            )
            local_chunks = rank_chunks(
                f"{state['objective']} {assignment['instruction']}",
                knowledge_chunks,
                top_k=3,
            )

            worker_llm = llm.with_structured_output(WorkerReport, include_raw=True)
            prompt = (
                f"Ты сотрудник команды. Роль: {worker['role']} ({worker['seniority']}).\n"
                f"Навыки: {', '.join(worker.get('skills', []))}.\n"
                f"Ответственность: {worker['responsibility']}.\n\n"
                f"Назначение:\n{_json_dump(assignment)}\n\n"
                f"Контекст общей цели:\n{state['objective']}\n\n"
                f"Контекст документов:\n{context_note or '[none]'}\n\n"
                f"Top local chunks:\n{_json_dump(local_chunks)}\n\n"
                f"Internet context:\n{search_context or '[none]'}\n\n"
                f"Image context:\n{image_context or '[none]'}\n\n"
                "Верни результат. Если задача требует код/артефакты, заполни file_changes (path+content). "
                "Если нужно запускать проверки/сборку, добавь commands. "
                "Если информации не хватает, ставь needs_info или blocked и предложи next_steps."
            )
            invoke_result = worker_llm.invoke(prompt)
            report = invoke_result["parsed"]
            usage_total = _merge_usage(usage_total, _extract_usage(invoke_result.get("raw")))
            report.task_id = assignment["task_id"]
            report.worker_id = assignment["worker_id"]

            report_dict = report.model_dump()
            new_reports.append(report_dict)
            current_reports.append(report_dict)

        result = {"reports": current_reports, "assignments": [], "token_usage": usage_total}
        emit(
            "execute_workers",
            state["iteration"],
            {
                "new_reports": new_reports,
                "reports_total": len(current_reports),
            },
        )
        return result

    def pm_review_node(state: FactoryState) -> Dict[str, Any]:
        iteration = state["iteration"] + 1

        reviewer = llm.with_structured_output(PMDecision, include_raw=True)
        prompt = (
            "Ты PM-оркестратор. Проверь отчеты сотрудников и реши: завершить, продолжить или запросить уточнения.\n\n"
            f"Подключенные навыки:\n{skills_text}\n\n"
            f"Цель:\n{state['objective']}\n\n"
            f"Контекст:\n{context_note or '[none]'}\n\n"
            f"Отчеты:\n{_json_dump(state['reports'])}\n\n"
            "Правила:\n"
            "1) Если не хватает входных данных от пользователя, ставь decision=needs_info и заполни questions.\n"
            "2) Если нужен следующий цикл, ставь continue и next_tasks.\n"
            "3) Если цель достигнута, ставь complete."
        )
        invoke_result = reviewer.invoke(prompt)
        decision = invoke_result["parsed"]
        usage = _extract_usage(invoke_result.get("raw"))

        # Deterministic safety rules:
        # if workers require more input or PM already produced questions,
        # run must not be marked complete.
        has_worker_needs_info = any(
            str(item.get("status", "")).lower() == "needs_info" for item in state["reports"]
        )
        if has_worker_needs_info and decision.decision != "needs_info":
            decision.decision = "needs_info"
            if not decision.questions:
                decision.questions = [
                    ClarificationQuestion(
                        question_id="Q1",
                        question_text="Уточните недостающие требования по задаче.",
                        rationale="Сотрудники сообщили needs_info; без уточнений завершение некорректно.",
                    )
                ]

        if decision.questions and decision.decision != "needs_info":
            decision.decision = "needs_info"

        if decision.decision == "needs_info" and not decision.questions:
            decision.questions = [
                ClarificationQuestion(
                    question_id="Q1",
                    question_text="Уточните недостающие требования к проекту.",
                    rationale="Без этого нельзя завершить задачу корректно.",
                )
            ]

        if iteration >= max_iterations and decision.decision == "continue":
            decision.decision = "complete"
            decision.summary = (
                f"Остановлено по лимиту итераций ({max_iterations}). "
                f"Текущее состояние: {decision.summary}"
            )
            decision.reason = "Достигнут лимит итераций"
            decision.next_tasks = []

        result = {
            "iteration": iteration,
            "pm_decision": decision.decision,
            "pm_summary": decision.summary,
            "pending_tasks": [t.model_dump() for t in decision.next_tasks],
            "questions": [q.model_dump() for q in decision.questions],
            "token_usage": _merge_usage(state.get("token_usage", {}), usage),
        }
        emit("pm_review", iteration, result)
        return result

    def route_after_review(state: FactoryState) -> str:
        if state["pm_decision"] == "complete":
            return "finish"
        if state["pm_decision"] == "needs_info":
            return "finish"
        return "dispatch"

    graph = StateGraph(FactoryState)
    graph.add_node("pm_plan", pm_plan_node)
    graph.add_node("dispatch", dispatch_node)
    graph.add_node("execute_workers", execute_workers_node)
    graph.add_node("pm_review", pm_review_node)

    graph.add_edge(START, "pm_plan")
    graph.add_edge("pm_plan", "dispatch")
    graph.add_edge("dispatch", "execute_workers")
    graph.add_edge("execute_workers", "pm_review")
    graph.add_conditional_edges(
        "pm_review",
        route_after_review,
        {
            "dispatch": "dispatch",
            "finish": END,
        },
    )

    return graph.compile()


def run_factory(
    task: str,
    model: str,
    max_iterations: int,
    on_event: EventCallback | None = None,
    skills: list[dict[str, Any]] | None = None,
    context_note: str = "",
    knowledge_chunks: list[str] | None = None,
) -> Dict[str, Any]:
    app = build_graph(
        model_name=model,
        max_iterations=max_iterations,
        on_event=on_event,
        skills=skills,
        context_note=context_note,
        knowledge_chunks=knowledge_chunks,
    )
    initial_state: FactoryState = {
        "user_task": task,
        "objective": "",
        "team_spec": [],
        "pending_tasks": [],
        "assignments": [],
        "reports": [],
        "pm_summary": "",
        "pm_decision": "continue",
        "iteration": 0,
        "questions": [],
        "token_usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
    }
    return app.invoke(initial_state)
