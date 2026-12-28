"""禁止コマンドの判定。文字列ではなく、コマンドの語で見分けることを確かめる。"""

from __future__ import annotations

import pytest

from agentflow.cores.claude.shell_guard import denied_command, split_commands

EXTRA = (("mytool", "asks", "answer"),)


@pytest.mark.parametrize(
    "command",
    [
        "git push",
        "git push --force origin main",
        "cd x && git push",
        "git status; git push",
        "git status\ngit push",
        "git log | cat & git push",
        "git -C ../repo -c a.b=c push",
        "/usr/bin/git push",
        'git "push"',
        "git pu\\\nsh",
        "(git push)",
        "{ git push; }",
        "if true; then git push; fi",
        "FOO=1 BAR='a b' git push",
        "env FOO=1 git push",
        "timeout 60 git push",
        "uv run --project x git push",
        "echo $(git push)",
        'echo "`git push`"',
        'echo "$(cd x; git push)"',
        "bash -c 'git push'",
        "zsh -lc 'cd x && git push'",
        "sudo bash -c 'git push'",
        "eval 'git push'",
        "cat <<'EOF'\ntext\nEOF\ngit push",
        "echo a # comment\ngit push",
        "git log --grep=a#1 && git push",
        "git commit --no-verify -m x",
        "git commit --no-veri -m x",
        "git commit -n -m x",
        "git commit -anm x",
        "git commit -m x -n",
        "git merge --no-verify topic",
        "gh pr create --title x",
        "gh -R o/r pr merge 1",
        "gh pr -R o/r comment 1 --body x",
        "gh issue close 1",
        "gh api -X POST repos/o/r/issues",
        "gh api --method=DELETE repos/o/r",
        "gh api repos/o/r/issues -f title=x",
        "gh api repos/o/r/issues --field=title=x",
        "gh api graphql -f query='mutation { x }'",
        "mytool asks answer run 1",
        "uv run mytool --log-dir x asks answer run 1",
    ],
)
def test_denied(command):
    assert denied_command(command, EXTRA)


@pytest.mark.parametrize(
    "command",
    [
        "echo 'git push'",
        'echo "git push"',
        "rg 'git push' docs | head",
        "git stash push",
        "git log --oneline -n 5",
        "git commit -m 'git push を止める'",
        "git commit -m '--no-verify は使わない'",
        "git commit -m -n",
        "git commit -mn",
        "git commit -am 'fix: never run'",
        "git merge -n topic",
        "git commit -F - <<'EOF'\nfix: x\n\ngit push は使わない\nEOF",
        "git commit -m \"$(cat <<'EOF'\ngit push\nEOF\n)\"",
        "ls # git push",
        "cat <<< 'git push'",
        "gh pr view 1 --comments",
        "gh pr list -R o/r",
        "gh pr create --help",
        "gh search code x",
        "gh auth status",
        "gh api repos/o/r/issues",
        "gh api -X GET search/issues -f q=x",
        "gh api graphql -f query='query { viewer { login } }'",
        "mytool asks list",
        "mytool run 'asks answer'",
        "python scripts/commit.py -m 'x'",
        "bash scripts/x.sh",
        "",
        "echo 'unclosed",
    ],
)
def test_allowed(command):
    assert denied_command(command, EXTRA) is None


def test_split_commands():
    assert split_commands("a 'b c' \"\" && d|e") == [["a", "b c", ""], ["d"], ["e"]]
    assert split_commands("a $(b c) d") == [["b", "c"], ["a", "$(b c)", "d"]]
