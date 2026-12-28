"""ホスト側の GitHub CLI（`gh`）呼び出し。worker が使う関数だけを持つ。"""

from __future__ import annotations

import json
import subprocess
from urllib.parse import urlencode


class GitHubError(RuntimeError):
    """`gh` の失敗や、期待した応答が得られなかった場合に送出する。"""


def _run_gh(args: list[str], input: str | None = None) -> str:
    try:
        result = subprocess.run(
            ["gh", *args], input=input, capture_output=True, text=True, encoding="utf-8", timeout=35
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitHubError(f"gh {args[0]} failed: {exc}") from exc
    if result.returncode != 0:
        raise GitHubError(f"gh {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def get_issue(owner: str, repo: str, issue_number: int) -> dict:
    """ISSUE の number・title・body・labels を取得する。

    ラベルは `model:` の解決に必要なので、起動のたびに取り直す。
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


def get_default_branch(owner: str, repo: str) -> str:
    value = _run_gh(["repo", "view", f"{owner}/{repo}", "--json", "defaultBranchRef"])
    ref = json.loads(value).get("defaultBranchRef")
    if not ref or not ref.get("name"):
        raise GitHubError("The configured repository has no default branch")
    return ref["name"]


def get_pr_for_branch(owner: str, repo: str, branch: str, base: str) -> dict | None:
    """head・base・両方のリポジトリが一致する open な PR を返す。無ければ None。"""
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


def build_pr_body(issue_number: int) -> str:
    """PR の本文。エージェントの発話は外部入力の影響を受けるので載せず、固定の文だけにする。"""
    return "\n".join(
        [
            f"Closes #{issue_number}",
            "",
            "この PR は、上の ISSUE をもとに AI（Claude）が自動で作りました。",
            "",
            "- テストは実行していません。",
            "- マージの前に、人が差分を読み、動作を確かめてください。",
        ]
    )


def create_pr(owner: str, repo: str, branch: str, base: str, issue_number: int) -> None:
    """本文は `create_issue_comment` と同じ理由で stdin 経由で渡す。"""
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
            "--body-file",
            "-",
        ],
        input=build_pr_body(issue_number),
    )


def create_issue_comment(owner: str, repo: str, issue_number: int, body: str) -> None:
    """コメント本文はコマンドライン引数ではなくstdin(`--body-file -`)経由で渡す。

    長文・複数行本文でのWindows上のクォート崩れ/コマンドライン長制限を避けるため。
    """
    _run_gh(
        ["issue", "comment", str(issue_number), "--repo", f"{owner}/{repo}", "--body-file", "-"],
        input=body,
    )
