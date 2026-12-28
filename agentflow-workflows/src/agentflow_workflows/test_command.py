"""引数の事前パース・記録する argv・入れ直しの案内（command.py）のテスト。"""

import pytest

from agentflow.common import paths as paths_module
from agentflow.common.ask import AskLimits
from agentflow.common.loop import LoopOptions
from agentflow.common.run import print_event, print_final, print_results
from agentflow_workflows import command
from agentflow_workflows.todo_detail_runner import todo_detail_runner
from agentflow_workflows.todo_runner import todo_runner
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
        task_models=False,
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
                *("--max-total-cost-usd", "12.5", "--max-total-minutes", "90", "--wait"),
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
                max_total_cost_usd=12.5,
                call_cost_cap_usd=5.0,
                max_total_minutes=90.0,
                wait=True,
            ),
        ),
    ],
)
def test_command_line_and_config_reach_loop_options(tmp_path, monkeypatch, argv, expected):
    """上限・許すブランチは設定から、残りはコマンドラインから LoopOptions に入る。"""
    monkeypatch.chdir(tmp_path)
    awake = []
    monkeypatch.setattr(command, "keep_awake", lambda: awake.append(True))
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
        task_models=False,
    )
    assert code == 0
    assert received["options"] == expected
    assert awake == [True] * expected.wait  # 待たない実行では、端末のスリープを変えない


# --- 実行全体の上限 ---

_MIXED = """
[models]
default = "sonnet"
sonnet = { core = "claude", id = "s", note = "n" }
terra = { core = "codex", id = "t", note = "n" }
gem = { core = "agy", id = "g", note = "n" }
[workflows.WORKFLOW]
max_iterations = 5
max_stagnant = 2
ALLOWED
"""
_COMPONENT = """
[workflows.WORKFLOW.components.NAME]
limits.timeout_seconds = 5
limits.claude = { max_turns = 3, max_budget_usd = BUDGET }
limits.codex = { max_items = 5, max_total_tokens = 100 }
limits.agy = { max_steps = 5, max_total_tokens = 100 }
"""
_RUNNERS = {
    "todo_runner": (todo_runner, {"worker": 2.0}),
    "todo_detail_runner": (todo_detail_runner, {"plan": 1.0, "execute": 2.0, "split": 1.0}),
}


@pytest.fixture
def start(tmp_path, monkeypatch):
    """claude・codex・agy の混ざった設定で main() を呼び、run() に渡った LoopOptions を返す。"""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(command, "check_core_dependencies", lambda *args: None)

    def invoke(workflow, *argv, allowed=None, execute_model=None):
        module, budgets = _RUNNERS[workflow]
        text = _MIXED.replace("ALLOWED", f"allowed_models = {allowed}" if allowed else "")
        for name, budget in budgets.items():
            text += _COMPONENT.replace("NAME", name).replace("BUDGET", str(budget))
            if name == "execute" and execute_model:
                text += f'model = "{execute_model}"\n'
        config = tmp_path / "config.toml"
        config.write_text(text.replace("WORKFLOW", workflow), encoding="utf-8")
        received = {}

        async def run(*args, **kwargs):
            received.update(kwargs)
            return 0

        monkeypatch.setattr(module, "run", run)
        assert module.main(["goal", "--config", str(config), *argv]) == 0
        return received["options"]

    return invoke


CLAUDE_ONLY = ["sonnet"]


@pytest.mark.parametrize(
    "workflow, options",
    [
        pytest.param("todo_runner", {}, id="catalog-has-other-cores"),
        pytest.param("todo_detail_runner", {"allowed": CLAUDE_ONLY}, id="allowed-claude"),
    ],
)
def test_total_cost_uses_the_largest_cap(start, workflow, options):
    """1 回の上限は、使いうるコンポーネントの中の最大値（execute の 2.0）。ちょうど同じ額なら動ける。"""
    chosen = start(workflow, "--max-total-cost-usd", "2", **options)
    assert (chosen.max_total_cost_usd, chosen.call_cost_cap_usd) == (2.0, 2.0)


@pytest.mark.parametrize(
    "workflow, argv, options, message",
    [
        pytest.param("todo_runner", ["--model", "terra"], {}, "コア codex", id="model"),
        pytest.param("todo_detail_runner", [], {}, "コア codex", id="allowed-omitted"),
        pytest.param(
            "todo_detail_runner", [], {"allowed": ["sonnet", "terra"]}, "コア codex", id="allowed"
        ),
        pytest.param(
            "todo_detail_runner",
            ["--model", "gem"],
            {"allowed": CLAUDE_ONLY},
            "コア agy",
            id="detail-model",
        ),
        pytest.param(
            "todo_detail_runner",
            [],
            {"allowed": CLAUDE_ONLY, "execute_model": "gem"},
            "コア agy",
            id="component-model",
        ),
    ],
)
def test_total_cost_is_refused_without_a_cap(start, capsys, workflow, argv, options, message):
    with pytest.raises(SystemExit) as exc:
        start(workflow, "--max-total-cost-usd", "50", *argv, **options)
    assert exc.value.code == 2
    assert message in capsys.readouterr().err
    # 時間の上限は、どのコアでも使える
    assert start(workflow, "--max-total-minutes", "5", *argv, **options).max_total_minutes == 5


def test_total_cost_below_one_call_is_refused(start, capsys):
    with pytest.raises(SystemExit):
        start("todo_detail_runner", "--max-total-cost-usd", "1.5", allowed=CLAUDE_ONLY)
    err = capsys.readouterr().err
    assert "--max-total-cost-usd 1.5 は 1 回の上限 2 より小さい" in err
    assert "components.execute] の limits.claude.max_budget_usd" in err


@pytest.mark.parametrize("option", ["--max-total-cost-usd", "--max-total-minutes"])
@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf"])
def test_totals_must_be_positive_numbers(start, capsys, option, value):
    with pytest.raises(SystemExit):
        start("todo_runner", f"{option}={value}")
    assert f"argument {option}: 正の数が必要です: {value}" in capsys.readouterr().err


def test_wait_needs_the_total_minutes(start, capsys):
    with pytest.raises(SystemExit) as exc:
        start("todo_runner", "--wait")
    assert exc.value.code == 2
    assert "--wait は --max-total-minutes と一緒に使います" in capsys.readouterr().err


# --- 質問（--ask） ---


def test_ask_is_off_by_default(start):
    assert start("todo_runner").ask is None


@pytest.mark.parametrize(
    "workflow, argv, options",
    [
        pytest.param("todo_runner", [], {}, id="catalog-has-other-cores"),
        pytest.param("todo_runner", ["--model", "terra"], {}, id="codex"),
        pytest.param("todo_detail_runner", [], {"allowed": ["sonnet", "terra"]}, id="allowed"),
    ],
)
def test_ask_shows_the_commands(start, workflow, argv, options):
    ask = start(workflow, "--ask", *argv, **options).ask
    assert ask.limits == AskLimits()
    assert "agentflow-workflows asks wait {run_id}\n" in ask.start_hint
    assert ask.start_hint.endswith("agentflow-workflows asks reply {run_id}")
    assert ask.question_hint.endswith("agentflow-workflows asks answer {run_id} {number}")


def test_ask_commands_carry_the_log_dir(start, tmp_path):
    ask = start("todo_runner", "--ask", "--log-dir", "my logs").ask
    where = f"--log-dir '{tmp_path.resolve() / 'my logs'}'"
    assert f"asks wait {{run_id}} {where}\n" in ask.start_hint
    assert ask.question_hint.endswith(f"asks answer {{run_id}} {{number}} {where}")


def test_ask_limits_come_from_the_config_and_the_option_wins(start, monkeypatch):
    monkeypatch.setitem(
        globals(), "_MIXED", _MIXED + "[ask]\ntimeout_minutes = 7\nmax_questions = 2\n"
    )
    assert start("todo_runner", "--ask").ask.limits == AskLimits(7, 2)
    chosen = start("todo_runner", "--ask", "--ask-timeout-minutes", "0.5")
    assert chosen.ask.limits == AskLimits(0.5, 2)


@pytest.mark.parametrize(
    "workflow, argv, options",
    [
        pytest.param("todo_runner", ["--model", "gem"], {}, id="model"),
        pytest.param("todo_detail_runner", [], {}, id="allowed-omitted"),
        pytest.param("todo_detail_runner", [], {"allowed": ["sonnet", "gem"]}, id="allowed"),
        pytest.param(
            "todo_detail_runner",
            [],
            {"allowed": CLAUDE_ONLY, "execute_model": "gem"},
            id="component-model",
        ),
    ],
)
def test_ask_is_refused_when_a_usable_core_cannot_ask(start, capsys, workflow, argv, options):
    with pytest.raises(SystemExit) as exc:
        start(workflow, "--ask", *argv, **options)
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "この実行で使いうるモデル: gem（コア agy）。" in err


def test_ask_timeout_needs_ask(start, capsys):
    with pytest.raises(SystemExit) as exc:
        start("todo_runner", "--ask-timeout-minutes", "5")
    assert exc.value.code == 2
    assert "--ask-timeout-minutes は --ask と一緒に使います" in capsys.readouterr().err
