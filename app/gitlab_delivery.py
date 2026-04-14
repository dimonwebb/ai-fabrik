from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import requests


def collect_text_files(workspace: Path, max_files: int = 120) -> list[dict[str, str]]:
    actions: list[dict[str, str]] = []
    for path in sorted(workspace.rglob("*")):
        if not path.is_file():
            continue
        if ".git" in path.parts:
            continue
        rel = path.relative_to(workspace).as_posix()
        if path.stat().st_size > 300_000:
            continue

        data = path.read_bytes()
        try:
            content = data.decode("utf-8")
            encoding = "text"
        except UnicodeDecodeError:
            content = base64.b64encode(data).decode("ascii")
            encoding = "base64"

        actions.append(
            {
                "action": "create",
                "file_path": rel,
                "content": content,
                "encoding": encoding,
            }
        )
        if len(actions) >= max_files:
            break
    return actions


def _upsert_action(actions: list[dict[str, str]], file_path: str, content: str) -> list[dict[str, str]]:
    for action in actions:
        if action.get("file_path") == file_path:
            action["action"] = "update"
            action["content"] = content
            action["encoding"] = "text"
            return actions
    actions.append({"action": "create", "file_path": file_path, "content": content, "encoding": "text"})
    return actions


def _ci_yaml(skill_config: dict[str, Any]) -> str:
    deploy_enabled = bool(skill_config.get("deploy_stage_enabled", True))
    deploy_host = str(skill_config.get("deploy_host", "")).strip()
    deploy_user = str(skill_config.get("deploy_user", "")).strip()
    deploy_path = str(skill_config.get("deploy_path", "")).strip()
    deploy_key_var = str(skill_config.get("deploy_ssh_key_var", "DEPLOY_SSH_KEY")).strip() or "DEPLOY_SSH_KEY"

    deploy_block = ""
    if deploy_enabled and deploy_host and deploy_user and deploy_path:
        deploy_block = f"""
deploy:
  stage: deploy
  image: alpine:3.20
  before_script:
    - apk add --no-cache openssh-client rsync
    - mkdir -p ~/.ssh
    - echo \"${{{deploy_key_var}}}\" > ~/.ssh/id_rsa
    - chmod 600 ~/.ssh/id_rsa
    - ssh-keyscan -H {deploy_host} >> ~/.ssh/known_hosts
  script:
    - rsync -av --delete . {deploy_user}@{deploy_host}:{deploy_path}
    - ssh {deploy_user}@{deploy_host} 'cd {deploy_path} && docker compose up --build -d web worker'
  only:
    - main
"""

    return f"""stages:
  - test
  - deploy

python-tests:
  stage: test
  image: python:3.11
  script:
    - python -m py_compile app/*.py
{deploy_block}
"""


def deliver_to_gitlab(skill_config: dict[str, Any], workspace: Path, run_id: str) -> dict[str, Any]:
    api_url = str(skill_config.get("api_url", "")).rstrip("/")
    token = str(skill_config.get("private_token", "")).strip()
    project_id = str(skill_config.get("project_id", "")).strip()
    base_branch = str(skill_config.get("default_branch", "main")).strip() or "main"
    prefix = str(skill_config.get("branch_prefix", "fabrik/run")).strip() or "fabrik/run"
    create_mr = bool(skill_config.get("create_merge_request", True))
    direct_push = bool(skill_config.get("direct_push", False))
    auto_merge_mr = bool(skill_config.get("auto_merge_mr", False))
    ensure_gitlab_ci = bool(skill_config.get("ensure_gitlab_ci", True))

    if not api_url or not token or not project_id:
        return {"status": "skipped", "reason": "missing gitlab config"}

    branch = base_branch if direct_push else f"{prefix}/{run_id[:8]}"
    headers = {"PRIVATE-TOKEN": token}

    actions = collect_text_files(workspace)
    if ensure_gitlab_ci:
        actions = _upsert_action(actions, ".gitlab-ci.yml", _ci_yaml(skill_config))

    if not actions:
        return {"status": "skipped", "reason": "no files to deliver"}

    commit_payload = {
        "branch": branch,
        "commit_message": f"Fabrik run {run_id}",
        "actions": actions,
    }
    if not direct_push:
        commit_payload["start_branch"] = base_branch

    commit_url = f"{api_url}/projects/{project_id}/repository/commits"
    commit_resp = requests.post(commit_url, headers=headers, json=commit_payload, timeout=30)
    if not commit_resp.ok:
        return {
            "status": "error",
            "step": "commit",
            "http_status": commit_resp.status_code,
            "body": commit_resp.text[:2000],
        }

    result: dict[str, Any] = {
        "status": "ok",
        "branch": branch,
        "commit": commit_resp.json(),
        "direct_push": direct_push,
    }

    if create_mr and not direct_push:
        mr_payload = {
            "source_branch": branch,
            "target_branch": base_branch,
            "title": f"Fabrik run {run_id}",
            "description": "Automated delivery from Fabrik Agent Factory",
            "remove_source_branch": False,
        }
        mr_url = f"{api_url}/projects/{project_id}/merge_requests"
        mr_resp = requests.post(mr_url, headers=headers, json=mr_payload, timeout=30)
        if mr_resp.ok:
            mr = mr_resp.json()
            result["merge_request"] = mr
            if auto_merge_mr:
                merge_url = f"{api_url}/projects/{project_id}/merge_requests/{mr['iid']}/merge"
                merge_resp = requests.put(merge_url, headers=headers, json={"merge_when_pipeline_succeeds": True}, timeout=30)
                result["merge_request_auto_merge"] = {
                    "ok": merge_resp.ok,
                    "status": merge_resp.status_code,
                    "body": merge_resp.text[:1200],
                }
        else:
            result["merge_request_error"] = {
                "http_status": mr_resp.status_code,
                "body": mr_resp.text[:1200],
            }

    return result
