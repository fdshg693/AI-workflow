"""引数の事前パース・記録する argv・入れ直しの案内（command.py）のテスト。"""

import pytest

from agentflow.common import paths as paths_module
from agentflow.common.loop import LoopOptions
from agentflow.common.run import print_event, print_final, print_results
from agentflow_workflows import command
from agentflow_workflows.command import (
    PACKAGE_ROOT,
    PathArgs,
    install_hint,
    preparse_path_args,
    recorded_argv,
    run_todo_loop,
)


def test_preparse_reads_only_path_args(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = preparse_path_args(
        ["goal", "--model", "x", "--config", "a.toml", "--log-dir=logs", "--help"]
    )
    assert paths == PathArgs(
        config=tmp_path.resolve() / "a.toml", log_dir=tmp_path.resolve() / "logs"
    )
    assert paths.log_file == tmp_path.resolve() / "logs" / "agent.jsonl"


def test_preparse_defaults_follow_the_resolution_order(tmp_path, monkeypatch):
    """未指定なら作業先の .agentflow/ を使う（common/paths.py の解決順）。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTFLOW_CONFIG", raising=False)
    monkeypatch.delenv("AGENTFLOW_LOG_DIR", raising=False)
    state = tmp_path / ".agentflow"
    state.mkdir()
    (state / "config.toml").write_text("", encoding="utf-8")
    paths = preparse_path_args(["goal", "--workdir", "w"])
    assert paths == PathArgs(
        config=state.resolve() / "config.toml", log_dir=state.resolve() / "logs"
    )


def test_preparse_without_any_config_exits_with_the_searched_places(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTFLOW_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(command, "PACKAGE_ROOT", tmp_path / "pkg")
    with pytest.raises(SystemExit) as exc:
        preparse_path_args([])
    message = str(exc.value.code)
    assert str(tmp_path.resolve() / ".agentflow" / "config.toml") in message
    assert str(tmp_path / "xdg" / "agentflow" / "config.toml") in message
    assert str(tmp_path / "pkg" / "config.toml") in message


def test_preparse_accepts_the_same_abbreviation_as_the_parser(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert preparse_path_args(["--conf", "a.toml"]).config == tmp_path.resolve() / "a.toml"


def test_recorded_argv_is_prefixed_with_the_command():
    assert recorded_argv("todo_runner", ["goal", "--commit"]) == [
        "agentflow-workflows",
        "todo_runner",
        "goal",
        "--commit",
    ]


def test_install_hint_uses_placeholder_without_source(monkeypatch, tmp_path):
    monkeypatch.setattr(command, "PACKAGE_ROOT", tmp_path)
    assert '"<agentflow-workflows のパス>[claude,codex]"' in install_hint(["claude", "codex"])


def test_install_hint_without_extras():
    assert f'"{PACKAGE_ROOT}"\n' in install_hint([])


def test_package_folder_is_searched_last_and_named_in_core_errors(tmp_path, monkeypatch):
    """このパッケージの config.toml・.env も探し、コアのエラー文に出る .env の一覧にも載る。"""
    package = tmp_path / "pkg"
    package.mkdir()
    (package / "config.toml").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTFLOW_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(command, "PACKAGE_ROOT", package)
    assert preparse_path_args([]).config == (package / "config.toml").resolve()
    assert str(package / ".env") in paths_module.env_hint()


@pytest.mark.parametrize(
    "options, printer",
    [
        ([], print_event),
        (["--show", "tools"], print_event),
        (["--show", "final"], print_final),
        (["--show", "results"], print_results),
    ],
)
def test_show_selects_the_printer(tmp_path, monkeypatch, options, printer):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(command, "check_core_dependencies", lambda *args: None)
    received = {}

    async def run(*args, **kwargs):
        received.update(kwargs)
        return 0

    code = run_todo_loop(
        "todo_runner",
        "説明",
        run,
        ["goal", "--config", str(PACKAGE_ROOT / "config.example.toml"), *options],
        model_help="モデル",
        workdir_default="work",
    )
    assert code == 0
    assert received["on_event"] is printer


@pytest.mark.parametrize(
    "argv, expected",
    [
        ([], LoopOptions(20, 3, commit_branch_prefixes=("agent/",))),
        (
            [
                *("--max-iterations", "7", "--max-stagnant", "4", "--commit"),
                *("--verify", "a b", "--verify", "c", "--verify-timeout", "9"),
                *("--require-verify", "--fix-final-verify"),
            ],
            LoopOptions(
                max_iterations=7,
                max_stagnant=4,
                commit=True,
                commit_branch_prefixes=("agent/",),
                verify=("a b", "c"),
                verify_timeout=9,
                require_verify=True,
                fix_final_verify=True,
            ),
        ),
    ],
)
def test_command_line_and_config_reach_loop_options(tmp_path, monkeypatch, argv, expected):
    """上限・許すブランチは設定から、残りはコマンドラインから LoopOptions に入る。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(command, "check_core_dependencies", lambda *args: None)
    example = (PACKAGE_ROOT / "config.example.toml").read_text(encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text(f'{example}\n[git]\ncommit_branch_prefixes = ["agent/"]\n', encoding="utf-8")
    received = {}

    async def run(*args, **kwargs):
        received.update(kwargs)
        return 0

    code = run_todo_loop(
        "todo_runner",
        "説明",
        run,
        ["goal", "--config", str(config), *argv],
        model_help="モデル",
        workdir_default="work",
    )
    assert code == 0
    assert received["options"] == expected
