from __future__ import annotations

import re
from typing import Any

import requests
from duckduckgo_search import DDGS
from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI


IMAGE_URL_RE = re.compile(r"https?://\S+\.(?:png|jpg|jpeg|webp|gif)", flags=re.IGNORECASE)


def summarize_skill_context(skills: list[dict[str, Any]]) -> str:
    if not skills:
        return "Навыки не подключены."

    lines = []
    for skill in skills:
        lines.append(
            f"- {skill['name']}: enabled={skill['enabled']}, hint={skill.get('prompt_hint', '')}, config={skill.get('config', {})}"
        )
    return "\n".join(lines)


def get_skill(skills: list[dict[str, Any]], name: str) -> dict[str, Any] | None:
    for skill in skills:
        if skill.get("name") == name and skill.get("enabled"):
            return skill
    return None


def web_search_context(query: str, skills: list[dict[str, Any]]) -> str:
    skill = get_skill(skills, "internet_search")
    if not skill:
        return ""

    config = skill.get("config") or {}
    max_results = int(config.get("max_results", 5))
    region = str(config.get("region", "wt-wt"))

    try:
        results = DDGS().text(query, region=region, max_results=max_results)
    except Exception as exc:  # noqa: BLE001
        return f"[internet_search unavailable: {exc}]"

    rows = []
    for item in results or []:
        title = item.get("title", "")
        url = item.get("href", "")
        body = item.get("body", "")
        rows.append(f"- {title} | {url} | {body}")

    if not rows:
        return "[internet_search: no results]"
    return "\n".join(rows)


def image_analysis_context(source_text: str, skills: list[dict[str, Any]], fallback_model: str) -> str:
    skill = get_skill(skills, "image_analysis")
    if not skill:
        return ""

    urls = IMAGE_URL_RE.findall(source_text)
    if not urls:
        return ""

    config = skill.get("config") or {}
    vision_model = str(config.get("vision_model") or fallback_model)
    llm = ChatOpenAI(model=vision_model, temperature=0)

    analyses = []
    for url in urls[:3]:
        try:
            msg = HumanMessage(
                content=[
                    {"type": "text", "text": "Опиши изображение для команды разработки: ключевые объекты, риски, полезные детали."},
                    {"type": "image_url", "image_url": {"url": url}},
                ]
            )
            resp = llm.invoke([msg])
            analyses.append(f"- {url}: {resp.content}")
        except Exception as exc:  # noqa: BLE001
            analyses.append(f"- {url}: [image analysis failed: {exc}]")

    return "\n".join(analyses)


def send_telegram_notification(skills: list[dict[str, Any]], message: str) -> bool:
    skill = get_skill(skills, "telegram_notify")
    if not skill:
        return False

    config = skill.get("config") or {}
    token = str(config.get("bot_token", "")).strip()
    chat_id = str(config.get("chat_id", "")).strip()

    if not token or not chat_id:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": message}

    try:
        resp = requests.post(url, json=payload, timeout=12)
        return resp.ok
    except Exception:  # noqa: BLE001
        return False
