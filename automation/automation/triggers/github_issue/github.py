"""監視に必要な gh 呼び出しだけを持つ。読み取り専用で、GitHub には書き込まない。"""

from __future__ import annotations

import json
import subprocess

GH_TIMEOUT_SECONDS = 35


class GitHubError(RuntimeError):
    """``gh`` の起動・実行に失敗したときに送出する。"""


def _run_gh(args: list[str]) -> str:
    try:
        result = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=GH_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitHubError(f"gh {args[0]} failed: {exc}") from exc
    if result.returncode != 0:
        raise GitHubError(f"gh {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def list_issues_with_label(owner: str, repo: str, label: str) -> list[dict]:
    """指定ラベルが付いた open の ISSUE を番号だけ取得する（ラベルごとに検索し、全文検索はしない）。"""
    out = _run_gh(
        [
            "issue",
            "list",
            "--repo",
            f"{owner}/{repo}",
            "--label",
            label,
            "--state",
            "open",
            "--json",
            "number",
        ]
    )
    return json.loads(out) if out.strip() else []


def get_last_label_actor(owner: str, repo: str, issue_number: int, label: str) -> str | None:
    """``label`` を最後に付与したユーザーのログインを返す（付け外しが複数回なら最後のもの）。"""
    out = _run_gh(
        ["api", f"repos/{owner}/{repo}/issues/{issue_number}/events", "--paginate", "--slurp"]
    )
    for page in reversed(json.loads(out)):
        for event in reversed(page):
            if event["event"] == "labeled" and event["label"]["name"] == label:
                return (event.get("actor") or {}).get("login")
    return None


def get_collaborator_logins(owner: str, repo: str) -> frozenset[str]:
    out = _run_gh(["api", f"repos/{owner}/{repo}/collaborators", "--paginate", "--jq", ".[].login"])
    return frozenset(line.strip() for line in out.splitlines() if line.strip())
