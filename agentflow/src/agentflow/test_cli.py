"""単一コマンド `agentflow`（cli.py）・ワークフロー登録表・--config / --log-dir の事前パースのテスト。"""

import inspect
import tomllib
from pathlib import Path

import pytest

from agentflow import cli
from agentflow.common.cli import PathArgs, preparse_path_args, recorded_argv
from agentflow.common.interface import Core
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


def test_config_without_other_workflow_tables(tmp_path, capsys):
    """使うワークフローのテーブルだけの設定で --help が通り、無いワークフローは --help でも止まる。"""
    text = EXAMPLE_CONFIG.read_text(encoding="utf-8")
    cut = text.index("[workflows.todo_detail_runner]")
    config = tmp_path / "config.toml"
    config.write_text(text[:cut], "utf-8")
    with pytest.raises(SystemExit) as exc:
        cli.main(["todo_runner", "--config", str(config), "--help"])
    assert exc.value.code == 0
    assert "agentflow todo_runner" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exc:
        cli.main(["todo_detail_runner", "--config", str(config), "--help"])
    assert "[workflows.todo_detail_runner] がありません" in str(exc.value.code)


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
    monkeypatch.setattr(
        Core, "missing_dependency", lambda self: None
    )  # テスト環境に extra が無くてよい
    argv = ["todo_runner", "g", "--config", str(EXAMPLE_CONFIG), "--log-dir", str(tmp_path)]
    assert cli.main(argv) == 0
    assert seen["goal"] == "g"
    assert seen["config_path"] == EXAMPLE_CONFIG.resolve()
    assert seen["log_file"] == tmp_path / "agent.jsonl"
    assert seen["argv"] == ["agentflow", *argv]


# --- 受け入れ: 別のリポジトリで `agentflow todo_runner --commit` ---
def _accept_config() -> str:
    """FakeCore（claude の名前）だけで全ワークフローを読める config.toml。"""
    from agentflow.common.config import WORKFLOW_SPECS

    lines = [
        "[models]",
        'default = "m"',
        "[models.m]",
        'core = "claude"',
        'id = "fake-model"',
        'note = "受け入れテスト"',
    ]
    settings = {"max_iterations": 3, "max_stagnant": 2}
    for name, spec in sorted(WORKFLOW_SPECS.items()):
        lines.append(f"[workflows.{name}]")
        lines += [f"{key} = {settings[key]}" for key in sorted(spec.settings)]
        for component in sorted(spec.components):
            lines += [
                f"[workflows.{name}.components.{component}]",
                "limits.timeout_seconds = 5",
                "limits.claude.max_turns = 3",
            ]
    return "\n".join(lines) + "\n"


def _git(repo: Path, *args: str) -> str:
    import subprocess

    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, encoding="utf-8", check=True
    ).stdout


def test_accept_commit_run_in_another_repository(tmp_path, monkeypatch, capsys):
    """作業先の .agentflow/config.toml だけを置いたリポジトリで、--commit 付きの todo_runner を回す。

    (1) 記録が <repo>/.agentflow/logs/runs/ に残る (2) .agentflow/ はコミットされず、state ファイル以外の
    差分も残らない (3) `agentflow runs list` にその実行が出る。
    """
    import json

    from agentflow.common import config as config_module
    from agentflow.common.fake_core import FakeCore, FakeStep
    from agentflow.common.registry import Registry

    repo = tmp_path / "other-repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "test")
    (repo / "README.md").write_text("# other\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "init")
    _git(repo, "switch", "-q", "-c", "dogfood/accept")
    # 利用者が手で置く設定。.agentflow/.gitignore はまだ無い（agentflow が作る）
    (repo / ".agentflow").mkdir()
    (repo / ".agentflow" / "config.toml").write_text(_accept_config(), encoding="utf-8")

    monkeypatch.chdir(repo)
    for name in ("AGENTFLOW_CONFIG", "AGENTFLOW_LOG_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    tasks = {"tasks": [{"id": 1, "title": "hello を書く", "status": "done"}]}
    core = FakeCore(
        [FakeStep(writes={"todo.json": json.dumps(tasks), "hello.txt": "hello\n"})], name="claude"
    )
    monkeypatch.setattr(
        config_module, "default_registry", lambda: Registry(modules={}, cores={"claude": core})
    )

    assert cli.main(["todo_runner", "hello を書く", "--workdir", ".", "--commit"]) == 0
    capsys.readouterr()

    # (1) 作業先の .agentflow/logs/ に記録され、.agentflow/ は自分を ignore する
    state = repo.resolve() / ".agentflow"
    run_dirs = sorted((state / "logs" / "runs").iterdir())
    assert len(run_dirs) == 1
    run_id = run_dirs[0].name
    assert (state / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert len(core.requests) == 1

    # (2) 成果物はコミットされ、.agentflow/ は入らない。残るのは state ファイル（todo.json）だけ
    committed = _git(repo, "log", "--name-only", "--format=", "main..dogfood/accept").split()
    assert committed == ["hello.txt"]
    leftovers = {line[3:] for line in _git(repo, "status", "--porcelain").splitlines()}
    assert leftovers <= {"todo.json", "NEXT.md"}
    assert f"Run-Id: {run_id}" in _git(repo, "log", "-1", "--format=%B")

    # (3) `agentflow runs list` が既定（作業先の .agentflow/logs/）でその実行を出す
    assert cli.main(["runs", "list"]) == 0
    assert run_id in capsys.readouterr().out


@pytest.mark.parametrize("workflow", ["todo_runner", "todo_detail_runner"])
@pytest.mark.parametrize("flag", ["--require-verify", "--fix-final-verify"])
def test_verify_options_without_verify_are_rejected(tmp_path, capsys, workflow, flag):
    with pytest.raises(SystemExit) as exc_info:
        cli.main(
            [
                workflow,
                "goal",
                "--config",
                str(EXAMPLE_CONFIG),
                "--workdir",
                str(tmp_path),
                flag,
            ]
        )
    assert exc_info.value.code == 2
    assert f"{flag} は --verify と一緒に使います" in capsys.readouterr().err


# --- 起動時の extra の検査 ---
def _deps_config(tmp_path: Path) -> Path:
    """claude（既定）と codex（allowed_models だけ）、cursor（どこからも使わない）を持つ minimal_agent の設定。"""
    path = tmp_path / "config.toml"
    path.write_text(
        "\n".join(
            [
                "[models]",
                'default = "c"',
                '[models.c]\ncore = "claude"\nid = "c-id"\nnote = "n"',
                '[models.x]\ncore = "codex"\nid = "x-id"\nnote = "n"',
                '[models.u]\ncore = "cursor"\nid = "u-id"\nnote = "n"',
                "[workflows.minimal_agent]",
                'allowed_models = ["c", "x"]',
                "[workflows.minimal_agent.components.agent]",
                "limits.timeout_seconds = 5",
                "limits.claude = { max_turns = 3, max_budget_usd = 1.0 }",
                "limits.codex = { max_items = 3, max_total_tokens = 100 }",
                "limits.cursor = { max_turns = 3, max_total_tokens = 100 }",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    return path


def _fake_installed(monkeypatch, installed: set[str]) -> None:
    def missing(self):
        return None if self.sdk_extra is None or self.sdk_extra in installed else self.sdk_extra

    monkeypatch.setattr(Core, "missing_dependency", missing)


def test_missing_extra_stops_before_running_with_reinstall_command(tmp_path, monkeypatch):
    """allowed_models だけで使う codex の extra が無ければ、エージェントを呼ぶ前に入っている extra と合わせて案内する。"""
    from agentflow.workflows.minimal_agent import minimal_agent

    async def must_not_run(*args, **kwargs):
        raise AssertionError("検査の前にエージェントを呼んだ")

    monkeypatch.setattr(minimal_agent, "run", must_not_run)
    _fake_installed(monkeypatch, {"claude", "copilot"})
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["minimal_agent", "--config", str(_deps_config(tmp_path))])
    message = str(exc_info.value.code)
    assert "足りない extra: codex）" in message
    assert f'"{AGENTFLOW_ROOT}[claude,codex,copilot]"' in message  # 入っている extra を落とさない
    assert "--extra claude --extra codex --extra copilot" in message
    assert "skill-tools tools install agentflow" in message


def test_cli_model_outside_allowed_models_is_checked(tmp_path, monkeypatch):
    from agentflow.workflows.minimal_agent import minimal_agent

    async def fake_run(*args, **kwargs):
        return 0

    monkeypatch.setattr(minimal_agent, "run", fake_run)
    _fake_installed(monkeypatch, {"claude", "codex"})
    config = str(_deps_config(tmp_path))
    assert cli.main(["minimal_agent", "--config", config]) == 0  # 使わない cursor は要求しない
    with pytest.raises(SystemExit, match="足りない extra: cursor"):
        cli.main(["minimal_agent", "--config", config, "--model", "u"])


def test_help_does_not_require_extras(tmp_path, monkeypatch, capsys):
    _fake_installed(monkeypatch, set())
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["minimal_agent", "--config", str(_deps_config(tmp_path)), "--help"])
    assert exc_info.value.code == 0


def test_install_hint_uses_placeholder_without_source(monkeypatch, tmp_path):
    from agentflow.common import cli as common_cli

    monkeypatch.setattr(common_cli, "AGENTFLOW_ROOT", tmp_path)
    assert '"<agentflow のパス>[claude,codex]"' in common_cli.install_hint(["claude", "codex"])
