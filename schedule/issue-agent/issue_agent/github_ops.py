"""Host-side GitHub CLI wrappers."""

from __future__ import annotations

import json
import subprocess
from urllib.parse import urlencode


class GitHubOpsError(RuntimeError):
    """`gh`コマンドが非ゼロ終了した場合に送出する。"""


def _run_gh(args: list[str], input: str | None = None) -> str:
    try:
        result = subprocess.run(
            ["gh", *args], input=input, capture_output=True, text=True, encoding="utf-8", timeout=35
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitHubOpsError(f"gh {args[0]} failed: {exc}") from exc
    if result.returncode != 0:
        raise GitHubOpsError(f"gh {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def list_issues_with_label(owner: str, repo: str, label: str) -> list[dict]:
    """指定ラベルが付いたopen issueを取得する（ラベル値ごとに叩く。全文検索はしない）。"""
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


def get_issue(owner: str, repo: str, issue_number: int) -> dict:
    """指定ISSUEのtitle/body/labelsを取得する。

    `worker.py`は`--issue-number`しか受け取らないため、自分でこの関数を呼んで
    ISSUE本文を取得する（`check.py`が検索時に取得した内容をsubprocess引数として
    引き継がない設計）。
    """
    out = _run_gh(
        [
            "issue",
            "view",
            str(issue_number),
            "--repo",
            f"{owner}/{repo}",
            "--json",
            "number,title,body,labels",
        ]
    )
    return json.loads(out)


def get_last_label_actor(owner: str, repo: str, issue_number: int, label: str) -> str | None:
    """`label`を最後に付与したユーザーのログインを返す（複数回付け外しされた場合は最後のもの）。"""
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


def get_default_branch(owner: str, repo: str) -> str:
    value = _run_gh(["repo", "view", f"{owner}/{repo}", "--json", "defaultBranchRef"])
    ref = json.loads(value).get("defaultBranchRef")
    if not ref or not ref.get("name"):
        raise GitHubOpsError("The configured repository has no default branch")
    return ref["name"]


def get_pr_for_branch(owner: str, repo: str, branch: str, base: str) -> dict | None:
    repository = f"{owner}/{repo}"
    query = urlencode({"state": "open", "head": f"{owner}:{branch}", "base": base})
    for pr in json.loads(_run_gh(["api", f"repos/{repository}/pulls?{query}"])):
        head = pr["head"]
        target = pr["base"]
        if (
            head["ref"] == branch
            and target["ref"] == base
            and (head.get("repo") or {}).get("full_name", "").lower() == repository.lower()
            and target["repo"]["full_name"].lower() == repository.lower()
        ):
            return {"url": pr["html_url"], "number": pr["number"]}
    return None


def create_pr(owner: str, repo: str, branch: str, base: str, issue_number: int) -> None:
    _run_gh(
        [
            "pr",
            "create",
            "--repo",
            f"{owner}/{repo}",
            "--head",
            branch,
            "--base",
            base,
            "--title",
            f"ISSUE #{issue_number} の自動対応",
            "--body",
            f"Closes #{issue_number}",
        ]
    )


def create_issue_comment(owner: str, repo: str, issue_number: int, body: str) -> None:
    """コメント本文はコマンドライン引数ではなくstdin(`--body-file -`)経由で渡す。

    長文・複数行本文でのWindows上のクォート崩れ/コマンドライン長制限を避けるため。
    """
    _run_gh(
        ["issue", "comment", str(issue_number), "--repo", f"{owner}/{repo}", "--body-file", "-"],
        input=body,
    )
