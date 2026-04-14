from __future__ import annotations

import os
import subprocess
from pathlib import Path

from app.config import get_settings


SAFE_PREFIXES = (
    "npm ",
    "yarn ",
    "pnpm ",
    "python ",
    "python3 ",
    "pip ",
    "pytest",
    "uv ",
    "bash ",
    "sh ",
    "mkdir ",
    "ls",
    "cp ",
    "mv ",
    "cat ",
    "echo ",
)


def workspace_path(run_id: str) -> Path:
    root = Path(get_settings().workspace_root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / run_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def upload_path(run_id: str) -> Path:
    root = Path(get_settings().upload_root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / run_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_text_file(base: Path, relative_path: str, content: str) -> Path:
    cleaned = relative_path.strip().lstrip("/")
    target = (base / cleaned).resolve()
    base_resolved = base.resolve()
    if not str(target).startswith(str(base_resolved)):
        raise ValueError(f"Unsafe path: {relative_path}")

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def run_commands(base: Path, commands: list[str], timeout_sec: int = 180) -> list[dict]:
    results: list[dict] = []
    env = os.environ.copy()

    for command in commands:
        cmd = command.strip()
        if not cmd:
            continue
        if not any(cmd == prefix.strip() or cmd.startswith(prefix) for prefix in SAFE_PREFIXES):
            results.append({"command": cmd, "status": "skipped", "reason": "unsafe prefix"})
            continue

        try:
            completed = subprocess.run(
                cmd,
                cwd=str(base),
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                env=env,
            )
            results.append(
                {
                    "command": cmd,
                    "status": "ok" if completed.returncode == 0 else "failed",
                    "returncode": completed.returncode,
                    "stdout": completed.stdout[-4000:],
                    "stderr": completed.stderr[-4000:],
                }
            )
        except Exception as exc:  # noqa: BLE001
            results.append({"command": cmd, "status": "error", "reason": str(exc)})

    return results
