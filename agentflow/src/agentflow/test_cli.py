"""単一コマンド `agentflow`（cli.py）・ワークフロー登録表・--config / --log-dir の事前パースのテスト。"""

import inspect
from pathlib import Path

import pytest

from agentflow import cli
from agentflow.common.cli import PathArgs, preparse_path_args, recorded_argv
from agentflow.common.paths import AGENTFLOW_ROOT
from agentflow.workflows.registry import RESERVED_NAMES, WORKFLOWS, load_main

WORKFLOWS_DIR = Path(__file__).parent / "workflows"
EXAMPLE_CONFIG = AGENTFLOW_ROOT / "config.example.toml"


def run_cli(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


# --- 登録表 ---
@pytest.mark.parametrize("name", sorted(WORKFLOWS))
def test_registered_workflows_import_and_take_argv(name):
    main = load_main(name)
    assert "argv" in inspect.signature(main).parameters


def test_every_workflow_folder_is_registered():
    folders = {p.name for p in WORKFLOWS_DIR.iterdir() if (p / "__init__.py").is_file()}
    assert folders == set(WORKFLOWS)


def test_workflow_names_do_not_shadow_subcommands():
    assert not RESERVED_NAMES & set(WORKFLOWS)


# --- agentflow list / help / 未知の名前 ---
def test_list_shows_every_workflow_with_description(capsys):
    code, out, _ = run_cli(capsys, "list")
    assert code == 0
    for name, entry in WORKFLOWS.items():
        assert any(line.startswith(name) and entry.description in line for line in out.splitlines())


def test_list_rejects_arguments(capsys):
    code, _, err = run_cli(capsys, "list", "extra")
    assert code == 2
    assert "引数は取りません" in err


def test_no_arguments_prints_usage_and_fails(capsys):
    code, _, err = run_cli(capsys)
    assert code == 2
    assert "usage: agentflow" in err


def test_help_prints_usage(capsys):
    code, out, _ = run_cli(capsys, "help")
    assert code == 0
    assert "usage: agentflow" in out


def test_unknown_workflow_fails_with_known_names(capsys):
    code, _, err = run_cli(capsys, "no_such_flow")
    assert code == 2
    assert "no_such_flow" in err
    for name in WORKFLOWS:
        assert name in err


def test_help_for_unknown_workflow_fails(capsys):
    code, _, err = run_cli(capsys, "help", "no_such_flow")
    assert code == 2
    assert "no_such_flow" in err


def test_workflow_help_uses_agentflow_prog(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["minimal_agent", "--config", str(EXAMPLE_CONFIG), "--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: agentflow minimal_agent")
    assert "--config" in out and "--log-dir" in out


def test_runs_subcommand_is_forwarded(tmp_path, capsys):
    code, out, _ = run_cli(capsys, "runs", "list", "--log-file", str(tmp_path / "agent.jsonl"))
    assert code == 0
    assert "実行記録がありません" in out


# --- --config / --log-dir の事前パース ---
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
    from agentflow.common import paths as paths_module

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENTFLOW_CONFIG", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setattr(paths_module, "AGENTFLOW_ROOT", tmp_path / "pkg")
    with pytest.raises(SystemExit) as exc:
        preparse_path_args([])
    message = str(exc.value.code)
    assert str(tmp_path.resolve() / ".agentflow" / "config.toml") in message
    assert str(tmp_path / "xdg" / "agentflow" / "config.toml") in message


def test_preparse_accepts_the_same_abbreviation_as_the_parser(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert preparse_path_args(["--conf", "a.toml"]).config == tmp_path.resolve() / "a.toml"


def test_config_option_decides_parser_defaults(tmp_path, capsys):
    """--config の値で、argparse より前に読む config（ループ上限の既定値）が変わる。"""
    text = EXAMPLE_CONFIG.read_text(encoding="utf-8")
    assert "\nmax_iterations = 20\n" in text
    config = tmp_path / "config.toml"
    config.write_text(text.replace("\nmax_iterations = 20\n", "\nmax_iterations = 7\n", 1), "utf-8")
    with pytest.raises(SystemExit):
        cli.main(["todo_runner", "--config", str(config), "--help"])
    assert "既定: 7" in capsys.readouterr().out


def test_missing_config_exits_with_its_path(tmp_path):
    missing = tmp_path / "none.toml"
    with pytest.raises(SystemExit) as exc:
        cli.main(["minimal_agent", "--config", str(missing)])
    assert str(missing) in str(exc.value.code)


def test_recorded_argv_is_prefixed_with_the_command():
    assert recorded_argv("todo_runner", ["goal", "--commit"]) == [
        "agentflow",
        "todo_runner",
        "goal",
        "--commit",
    ]


def test_workflow_main_passes_log_dir_and_recorded_argv(tmp_path, monkeypatch):
    from agentflow.workflows.todo_runner import todo_runner

    seen = {}

    async def fake_run(goal, workdir, config, **kwargs):
        seen.update(kwargs, goal=goal, config_path=config.path)
        return 0

    monkeypatch.setattr(todo_runner, "run", fake_run)
    argv = ["todo_runner", "g", "--config", str(EXAMPLE_CONFIG), "--log-dir", str(tmp_path)]
    assert cli.main(argv) == 0
    assert seen["goal"] == "g"
    assert seen["config_path"] == EXAMPLE_CONFIG.resolve()
    assert seen["log_file"] == tmp_path / "agent.jsonl"
    assert seen["argv"] == ["agentflow", *argv]
