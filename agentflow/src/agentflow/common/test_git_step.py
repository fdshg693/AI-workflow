import subprocess

import pytest

from agentflow.common.git_step import (
    SUBJECT_WIDTH,
    GitStepError,
    build_message,
    check_commit_ready,
    commit_iteration,
    repo_state,
)

STATE = ("todo.json", "NEXT.md")


def git(repo, *args):
    return subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, encoding="utf-8", check=True
    ).stdout.strip()


def make_repo(path, branch="dogfood/test"):
    """一時リポジトリ。identity と署名はユーザーのグローバル設定に依らないようリポジトリに入れる。"""
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.name", "Test")
    git(path, "config", "user.email", "test@example.com")
    git(path, "config", "commit.gpgsign", "false")
    git(path, "config", "core.hooksPath", "/dev/null")
    (path / "README.md").write_text("init\n", encoding="utf-8")
    git(path, "add", "README.md")
    git(path, "commit", "-q", "-m", "init")
    if branch != "main":
        git(path, "switch", "-q", "-c", branch)
    return path


def test_repo_state_outside_git(tmp_path):
    assert not repo_state(tmp_path).is_repo
    assert "ワークツリーではありません" in check_commit_ready(tmp_path)


def test_ready_on_clean_dogfood_branch_ignoring_state_files(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "todo.json").write_text("{}", encoding="utf-8")
    (repo / "NEXT.md").write_text("next", encoding="utf-8")

    state = repo_state(repo, STATE)

    assert (state.branch, state.dirty, state.staged) == ("dogfood/test", False, False)
    assert check_commit_ready(repo, STATE) is None


def test_refuses_other_branch(tmp_path):
    repo = make_repo(tmp_path / "repo", branch="main")
    assert "dogfood/" in check_commit_ready(repo, STATE)


def test_custom_branch_prefixes(tmp_path):
    repo = make_repo(tmp_path / "repo", branch="feature/agent-x")
    assert check_commit_ready(repo, STATE, ("agent/", "feature/")) is None
    reason = check_commit_ready(repo, STATE, ("agent/",))
    assert "agent/" in reason and "feature/agent-x" in reason
    assert "dogfood/" in check_commit_ready(repo, STATE)  # 既定は dogfood/


def test_refuses_detached_head(tmp_path):
    repo = make_repo(tmp_path / "repo")
    git(repo, "switch", "-q", "--detach")
    assert "detached HEAD" in check_commit_ready(repo, STATE)


@pytest.mark.parametrize("staged", [False, True])
def test_refuses_dirty_start(tmp_path, staged):
    repo = make_repo(tmp_path / "repo")
    (repo / "work.txt").write_text("x", encoding="utf-8")
    if staged:
        git(repo, "add", "work.txt")
    assert "未コミットの変更" in check_commit_ready(repo, STATE)


def test_refuses_staged_change_outside_workdir(tmp_path):
    repo = make_repo(tmp_path / "repo")
    workdir = repo / "sub"
    workdir.mkdir()
    (repo / "README.md").write_text("changed\n", encoding="utf-8")
    git(repo, "add", "README.md")
    assert "未コミットの変更" in check_commit_ready(workdir, STATE)


def test_commit_excludes_state_files_and_reports_stat(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "todo.json").write_text("{}", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("a\nb\n", encoding="utf-8")
    (repo / "README.md").write_text("", encoding="utf-8")
    message = build_message("todo_runner", 1, "task", {"Run-Id": "r1", "Verify": None})

    info = commit_iteration(repo, message, STATE)

    assert info["hash"] == git(repo, "rev-parse", "HEAD")
    assert info["subject"] == "dogfood(todo_runner): iter 1 task"
    assert (info["files_changed"], info["insertions"], info["deletions"]) == (2, 2, 1)
    assert git(repo, "show", "--name-only", "--format=", "HEAD").splitlines() == [
        "README.md",
        "src/a.py",
    ]
    assert git(repo, "status", "--porcelain") == "?? todo.json"
    assert git(repo, "log", "-1", "--format=%(trailers:key=Run-Id,valueonly)") == "r1"


def test_commit_only_inside_workdir(tmp_path):
    repo = make_repo(tmp_path / "repo")
    workdir = repo / "sub"
    workdir.mkdir()
    (workdir / "in.txt").write_text("in", encoding="utf-8")
    (repo / "out.txt").write_text("out", encoding="utf-8")

    commit_iteration(workdir, "m", STATE)

    assert git(repo, "show", "--name-only", "--format=", "HEAD") == "sub/in.txt"


def test_commit_without_diff_returns_none(tmp_path):
    repo = make_repo(tmp_path / "repo")
    head = git(repo, "rev-parse", "HEAD")
    (repo / "NEXT.md").write_text("only state", encoding="utf-8")

    assert commit_iteration(repo, "m", STATE) is None
    assert git(repo, "rev-parse", "HEAD") == head


def test_commit_failure_raises(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("a", encoding="utf-8")
    # --no-verify では飛ばせない失敗: 必ず失敗する署名プログラム
    git(repo, "config", "commit.gpgsign", "true")
    git(repo, "config", "gpg.program", "false")

    with pytest.raises(GitStepError, match="git commit"):
        commit_iteration(repo, "m", STATE)


def test_build_message_cuts_subject_and_skips_none():
    message = build_message("w", 3, "x" * 100, {"Run-Id": "r", "Verify": None, "Iteration": 3})
    subject, _, body = message.partition("\n\n")
    assert subject.startswith("dogfood(w): iter 3 x") and subject.endswith("…")
    assert body == "Run-Id: r\nIteration: 3"


def test_build_message_subject_names_first_task_and_counts_rest():
    titles = ["タスクA", "タスクB", "タスクC"]
    message = build_message("w", 2, "ignored", {}, titles=titles)
    subject, _, body = message.partition("\n\n")
    assert subject == "dogfood(w): iter 2 タスクA ほか 2 件"
    assert body == "完了タスク:\n- タスクA\n- タスクB\n- タスクC"


def test_build_message_single_title_has_no_count():
    message = build_message("w", 2, "ignored", {}, titles=["タスクA"])
    subject, _, body = message.partition("\n\n")
    assert subject == "dogfood(w): iter 2 タスクA"
    assert body == "完了タスク:\n- タスクA"


def test_build_message_titles_override_summary():
    message = build_message("w", 1, "要約", {}, titles=["タスクA", "タスクB"])
    assert message.splitlines()[0] == "dogfood(w): iter 1 タスクA ほか 1 件"
    assert "要約" not in message


def test_build_message_long_first_title_keeps_count_within_width():
    titles = ["x" * 100, "タスクB"]
    subject = build_message("w", 2, "", {}, titles=titles).splitlines()[0]
    assert len(subject) == SUBJECT_WIDTH
    assert subject.startswith("dogfood(w): iter 2 x") and "…" in subject
    assert subject.endswith(" ほか 1 件")


def test_build_message_collapses_whitespace_in_titles():
    message = build_message("w", 1, "", {}, titles=["タスク\nA  です", "   ", "B"])
    subject, _, body = message.partition("\n\n")
    assert subject == "dogfood(w): iter 1 タスク A です ほか 1 件"
    assert body == "完了タスク:\n- タスク A です\n- B"


def test_commit_message_body_lists_all_task_names(tmp_path):
    repo = make_repo(tmp_path / "repo")
    (repo / "a.txt").write_text("a", encoding="utf-8")
    titles = ["最初のタスク", "二つ目のタスク", "三つ目のタスク"]
    message = build_message("todo_runner", 4, "", {"Run-Id": "r9"}, titles=titles)

    info = commit_iteration(repo, message, STATE)

    assert info["subject"] == "dogfood(todo_runner): iter 4 最初のタスク ほか 2 件"
    body = git(repo, "log", "-1", "--format=%B")
    for title in titles:
        assert f"- {title}" in body
    assert "Run-Id: r9" in body
