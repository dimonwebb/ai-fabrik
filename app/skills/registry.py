from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"


def load_skill_definitions() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    if not SKILLS_DIR.exists():
        return result

    for path in sorted(SKILLS_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        result.append(data)
    return result


def skill_map() -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in load_skill_definitions()}
