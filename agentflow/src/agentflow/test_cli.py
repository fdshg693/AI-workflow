"""単一コマンド `agentflow`（cli.py）と --config / --log-dir の事前パースのテスト。

実物のワークフローを通すテストは agentflow_workflows/test_cli.py に置く。
"""

import tomllib
from importlib.metadata import EntryPoint

import pytest

from agentflow import cli
from agentflow.common import workflow_registry
from agentflow.common.cli import PathArgs, preparse_path_args, recorded_argv
from agentflow.common.paths import AGENTFLOW_ROOT
from agentflow.common.workflow_registry import GROUP, WorkflowEntry, WorkflowSpec

FLOW = WorkflowEntry(f"{__name__}:flow_main", "テスト用の説明", spec=WorkflowSpec(frozenset({"a"})))


def flow_main(argv=None):
    print("flow", argv)
    return 7


def install(monkeypatch, **values):
    """entry points を values（名前=「モジュール:属性」）だけにする。"""
    points = [EntryPoint(name, value, GROUP) for name, value in values.items()]
    monkeypatch.setattr(workflow_registry, "entry_points", lambda group: points)


def run_cli(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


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


def test_version_prints_one_line_without_config(tmp_path, monkeypatch, capsys):
    """設定がどこにも無くても、pyproject.toml の版数だけを出し、何も作らない。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AGENTFLOW_CONFIG", str(tmp_path / "none.toml"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    pyproject = tomllib.loads((AGENTFLOW_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    code, out, err = run_cli(capsys, "--version")
    assert code == 0
    assert out == f"agentflow {pyproject['project']['version']}\n"
    assert err == ""
    assert list(tmp_path.iterdir()) == []


def test_runs_subcommand_is_forwarded(tmp_path, capsys):
    code, out, _ = run_cli(capsys, "runs", "list", "--log-file", str(tmp_path / "agent.jsonl"))
    assert code == 0
    assert "実行記録がありません" in out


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


def test_recorded_argv_is_prefixed_with_the_command():
    assert recorded_argv("todo_runner", ["goal", "--commit"]) == [
        "agentflow",
        "todo_runner",
        "goal",
        "--commit",
    ]


def test_install_hint_uses_placeholder_without_source(monkeypatch, tmp_path):
    from agentflow.common import cli as common_cli

    monkeypatch.setattr(common_cli, "AGENTFLOW_ROOT", tmp_path)
    assert '"<agentflow のパス>[claude,codex]"' in common_cli.install_hint(["claude", "codex"])


# --- ワークフローの登録と起動 ---
def test_workflow_receives_remaining_arguments(monkeypatch, capsys):
    install(monkeypatch, flow=f"{__name__}:FLOW")
    assert run_cli(capsys, "flow", "goal", "--x") == (7, "flow ['goal', '--x']\n", "")
    assert run_cli(capsys, "help", "flow") == (7, "flow ['--help']\n", "")


def test_list_keeps_going_past_a_broken_workflow(monkeypatch, capsys):
    install(monkeypatch, bad="no_such_module_xyz:X", flow=f"{__name__}:FLOW")
    code, out, err = run_cli(capsys, "list")
    assert code == 1
    assert "flow  テスト用の説明" in out
    assert "no_such_module_xyz" in out
    assert "uv tool install --reinstall" in err


def test_broken_workflow_does_not_stop_others(monkeypatch, capsys):
    install(monkeypatch, bad="no_such_module_xyz:X", flow=f"{__name__}:FLOW")
    assert run_cli(capsys, "flow")[0] == 7
    code, _, err = run_cli(capsys, "bad")
    assert code == 1
    assert "no_such_module_xyz" in err and "uv tool install --reinstall" in err


@pytest.mark.parametrize("argv", [["nope"], ["help", "nope"]])
def test_unknown_workflow_shows_known_names_and_reinstall(monkeypatch, capsys, argv):
    install(monkeypatch, flow=f"{__name__}:FLOW")
    code, _, err = run_cli(capsys, *argv)
    assert code == 2
    assert "'nope'（登録済み: flow）" in err
    assert "uv tool install --reinstall" in err


def test_list_without_any_workflow_explains_reinstall(monkeypatch, capsys):
    """entry points を持たない古いメタデータのままの editable インストール。"""
    install(monkeypatch)
    code, out, err = run_cli(capsys, "list")
    assert (code, out) == (1, "")
    assert "uv tool install --reinstall" in err


def test_invalid_registration_is_reported_without_traceback(monkeypatch, capsys):
    install(monkeypatch, runs=f"{__name__}:FLOW")
    code, _, err = run_cli(capsys, "list")
    assert code == 1
    assert "予約語" in err


def test_install_hint_without_extras():
    from agentflow.common.cli import install_hint

    assert f'"{AGENTFLOW_ROOT}"\n' in install_hint([])
