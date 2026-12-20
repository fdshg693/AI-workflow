from pathlib import Path

import pytest

from agentflow.common.config import invalid_tasks_model_error, load_config, normalize_model
from agentflow.common.fake_core import FakeCore
from agentflow.common.paths import AGENTFLOW_ROOT
from agentflow.common.registry import Registry

EXAMPLE = AGENTFLOW_ROOT / "config.example.toml"


def fake_registry() -> Registry:
    # 実 SDK に依存しないよう、同じ上限キーを検証する FakeCore を claude / codex として使う（見本の読み込みだけは本物の登録表で行う）。
    return Registry(
        modules={},
        cores={
            "claude": FakeCore(
                name="claude",
                limit_keys={"max_turns": "int", "max_budget_usd": "float"},
                provider_keys=frozenset({"api_key_env"}),
            ),
            "codex": FakeCore(
                name="codex", limit_keys={"max_items": "int", "max_total_tokens": "int"}
            ),
        },
    )


def load(path: Path):
    return load_config(path, registry=fake_registry())


MIXED = """
[models]
default = "sonnet"
[models.sonnet]
core = "claude"
id = "sonnet"
note = "通常"
role = "daily"
[models.luna]
core = "codex"
id = "gpt-luna"
note = "Codex"
[cores.claude]
[workflows.minimal_agent]
allowed_models = ["sonnet"]
[workflows.minimal_agent.components.agent]
limits.timeout_seconds = 60
limits.claude = { max_turns = 1, max_budget_usd = 1.0 }
[workflows.todo_runner]
max_iterations = 5
max_stagnant = 2
allowed_models = ["sonnet"]
[workflows.todo_runner.components.worker]
limits.timeout_seconds = 60
limits.claude = { max_turns = 3, max_budget_usd = 1.0 }
[workflows.todo_detail_runner]
max_iterations = 5
max_stagnant = 2
allowed_models = ["sonnet", "luna"]
[workflows.todo_detail_runner.components.plan]
limits.timeout_seconds = 60
limits.claude = { max_turns = 3, max_budget_usd = 1.0 }
limits.codex = { max_items = 10, max_total_tokens = 1000 }
[workflows.todo_detail_runner.components.execute]
model = "luna"
limits.timeout_seconds = 120
limits.claude = { max_turns = 5, max_budget_usd = 2.0 }
limits.codex = { max_items = 20, max_total_tokens = 2000 }
[workflows.todo_detail_runner.components.split]
limits.timeout_seconds = 60
limits.claude = { max_turns = 3, max_budget_usd = 1.0 }
limits.codex = { max_items = 10, max_total_tokens = 1000 }
"""


@pytest.fixture
def mixed(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(MIXED, encoding="utf-8")
    return path


def test_example_loads():
    # 見本は本物の登録表（cores.claude）で読む。SDK は run() まで import しないので extra は要らない
    config = load_config(EXAMPLE)
    assert config.catalog.default_id == "sonnet"
    assert config.catalog.is_allowed("fable")
    assert config.catalog.get("haiku").core == "claude"
    assert "`opus`" in config.catalog.prompt_block()
    assert config.workflow("todo_runner").settings == {"max_iterations": 20, "max_stagnant": 3}
    resolved = config.resolve_component("minimal_agent", "agent")
    assert resolved.alias == "sonnet"
    assert (resolved.limits.max_turns, resolved.limits.max_budget_usd) == (1, 5.0)
    assert resolved.timeout_seconds == 1800


@pytest.mark.parametrize(
    ("core", "alias", "provider", "runner_tokens"),
    [
        ("cursor", "cursor-composer", None, 200000),
        ("copilot", "copilot-byok", "copilot-openai", 200000),
        ("copilot_cli", "copilot-haiku", None, 1000000),
        ("cline", "cline-glm", "cline-pass", 1000000),
        ("agy", "agy-hydrogen", None, 500000),
    ],
)
def test_additional_core_example_resolves_in_all_workflows(
    tmp_path, core, alias, provider, runner_tokens
):
    lines = EXAMPLE.read_text(encoding="utf-8").splitlines()
    headers = {f"# [models.{alias}]"}
    if provider:
        headers.add(f"# [providers.{provider}]")
    uncomment_table = False
    for index, line in enumerate(lines):
        if not line:
            uncomment_table = False
        if line in headers:
            uncomment_table = True
        if uncomment_table or line.startswith(f"# limits.{core} = "):
            lines[index] = line.removeprefix("# ")

    path = tmp_path / "config.toml"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    config = load_config(path)
    for workflow, settings in config.workflows.items():
        for component in settings.components:
            resolved = config.resolve_component(workflow, component, cli_model=alias)
            assert resolved.core.name == core
            assert resolved.model.provider == provider
            # minimal_agent は 1 回の問い合わせなので、どのコアも 20 万のまま
            expected = 200000 if workflow == "minimal_agent" else runner_tokens
            assert resolved.limits.max_total_tokens == expected


def test_missing_file(tmp_path):
    path = tmp_path / "config.toml"
    with pytest.raises(FileNotFoundError, match="config.example.toml をコピー") as exc:
        load(path)
    assert str(path) in str(exc.value)


def test_model_priority(mixed):
    config = load(mixed)
    r = config.resolve_component("todo_detail_runner", "execute")
    assert (r.alias, r.core.name, r.limits, r.timeout_seconds) == (
        "luna",
        "codex",
        {"max_items": 20, "max_total_tokens": 2000},
        120,
    )
    # components.model より CLI、CLI よりタスクが優先
    assert (
        config.resolve_component("todo_detail_runner", "execute", cli_model="sonnet").alias
        == "sonnet"
    )
    r = config.resolve_component(
        "todo_detail_runner", "plan", task_model="luna", cli_model="sonnet"
    )
    assert (r.alias, r.limits) == ("luna", {"max_items": 10, "max_total_tokens": 1000})
    # 何も無ければ models.default
    assert config.resolve_component("todo_detail_runner", "plan").alias == "sonnet"


def test_resolve_rejects(mixed):
    config = load(mixed)
    with pytest.raises(ValueError, match="allowed_models"):
        config.resolve_component("todo_runner", "worker", task_model="missing")
    with pytest.raises(ValueError, match="カタログにありません"):
        config.resolve_component("todo_runner", "worker", cli_model="missing")
    # CLI の --model は allowed_models の外でもよいが、そのコアの上限が無ければ落とす
    with pytest.raises(ValueError, match=r"components\.worker\.limits\.codex"):
        config.resolve_component("todo_runner", "worker", cli_model="luna")


def test_allowed_catalog(mixed):
    config = load(mixed)
    catalog = config.allowed_catalog("todo_detail_runner")
    assert catalog.ids() == ("sonnet", "luna")
    assert "[default]" in catalog.prompt_block()
    assert normalize_model(" luna ", "sonnet", catalog) == ("luna", None)
    assert normalize_model(None, "sonnet", catalog) == ("sonnet", None)
    assert "id=2" in invalid_tasks_model_error([{"id": 1}, {"id": 2, "model": "bad"}], catalog)


def test_provider_parsed_by_core(mixed):
    text = (
        MIXED.replace('role = "daily"', 'role = "daily"\nprovider = "anthropic"')
        + '\n[providers.anthropic]\napi_key_env = "ANTHROPIC_API_KEY"\n'
    )
    mixed.write_text(text, encoding="utf-8")
    config = load(mixed)
    assert config.resolve_component("todo_runner", "worker", cli_model="sonnet").provider == {
        "api_key_env": "ANTHROPIC_API_KEY"
    }


@pytest.mark.parametrize(
    ("old", "new", "key"),
    [
        ('default = "sonnet"', 'default = "missing"', "models.default"),
        ('note = "通常"', 'note = ""', "models.sonnet.note"),
        ('core = "codex"', 'core = "nope"', "models.luna.core"),
        ('role = "daily"', 'role = "daily"\nunknown = 1', "models.sonnet.unknown"),
        ('role = "daily"', 'role = "daily"\nprovider = "missing"', "models.sonnet.provider"),
        ('id = "gpt-luna"', 'id = "gpt-luna"\napi_key = "x"', "models.luna.api_key"),
        ("[cores.claude]", '[cores.claude]\nauth_token = "x"', "cores.claude.auth_token"),
        ("[cores.claude]", "[cores.claude]\nfoo = 1", "cores.claude.foo"),
        ("[cores.claude]", "[cores.unknown]", "cores.unknown"),
        ("max_iterations = 5", "max_iterations = 0", "workflows.todo_runner.max_iterations"),
        (
            'allowed_models = ["sonnet"]\n[workflows.todo_runner.components',
            'allowed_models = ["sonnet"]\nextra = 1\n[workflows.todo_runner.components',
            "workflows.todo_runner.extra",
        ),
        (
            'allowed_models = ["sonnet", "luna"]',
            'allowed_models = ["sonnet", "missing"]',
            "workflows.todo_detail_runner.allowed_models[1]",
        ),
        (
            'model = "luna"',
            'model = "missing"',
            "workflows.todo_detail_runner.components.execute.model",
        ),
        (
            "limits.timeout_seconds = 120",
            "limits.timeout_seconds = -1",
            "workflows.todo_detail_runner.components.execute.limits.timeout_seconds",
        ),
        (
            "max_items = 20,",
            "max_items = 20, bogus = 1,",
            "workflows.todo_detail_runner.components.execute.limits.codex.bogus",
        ),
        (
            "max_turns = 5,",
            "max_turns = true,",
            "workflows.todo_detail_runner.components.execute.limits.claude.max_turns",
        ),
        (
            "limits.codex = { max_items = 20, max_total_tokens = 2000 }\n",
            "",
            "workflows.todo_detail_runner.components.execute.limits.codex",
        ),
        (
            "[workflows.todo_detail_runner.components.split]",
            "[workflows.todo_detail_runner.components.split]\nlimits.missing = {}",
            "workflows.todo_detail_runner.components.split.limits.missing",
        ),
        (
            "[workflows.todo_detail_runner.components.split]",
            "[workflows.todo_detail_runner.components.split]\noptions.claude = { x = 1 }",
            "workflows.todo_detail_runner.components.split.options.claude.x",
        ),
        (
            "[workflows.todo_detail_runner.components.split]",
            "[workflows.todo_detail_runner.components.other]",
            "workflows.todo_detail_runner.components.other",
        ),
        (
            "[cores.claude]",
            "[git]\ncommit_branch_prefixes = []\n[cores.claude]",
            "git.commit_branch_prefixes",
        ),
        (
            "[cores.claude]",
            '[git]\ncommit_branch_prefixes = [""]\n[cores.claude]',
            "git.commit_branch_prefixes[0]",
        ),
        (
            "[cores.claude]",
            '[git]\ncommit_branch_prefixes = "agent/"\n[cores.claude]',
            "git.commit_branch_prefixes",
        ),
        ("[cores.claude]", "[git]\nother = 1\n[cores.claude]", "git.other"),
    ],
)
def test_invalid_config(mixed, old, new, key):
    assert old in MIXED
    mixed.write_text(MIXED.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ValueError) as exc:
        load(mixed)
    assert str(mixed.resolve()) in str(exc.value)
    assert key in str(exc.value)


def test_limits_required_for_allowed_models_core(mixed):
    # allowed_models を省略するとカタログ全体（luna = codex を含む）が候補になり、limits.codex が要る
    text = MIXED.replace(
        'max_stagnant = 2\nallowed_models = ["sonnet"]\n[workflows.todo_runner',
        "max_stagnant = 2\n[workflows.todo_runner",
        1,
    )
    assert text != MIXED
    mixed.write_text(text, encoding="utf-8")
    with pytest.raises(
        ValueError, match=r"workflows\.todo_runner\.components\.worker\.limits\.codex"
    ):
        load(mixed)


def test_unreferenced_provider(mixed):
    mixed.write_text(MIXED + '\n[providers.unused]\napi_key_env = "X"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="providers.unused"):
        load(mixed)


def test_commit_branch_prefixes_default_and_override(mixed):
    mixed.write_text(MIXED, encoding="utf-8")
    assert load(mixed).commit_branch_prefixes == ("dogfood/",)

    mixed.write_text(
        MIXED.replace(
            "[cores.claude]",
            '[git]\ncommit_branch_prefixes = ["agent/", "bot/"]\n[cores.claude]',
            1,
        ),
        encoding="utf-8",
    )
    assert load(mixed).commit_branch_prefixes == ("agent/", "bot/")


def _only_todo_runner() -> str:
    """MIXED から [workflows.todo_runner] 以外のワークフローのテーブルを除いた設定。"""
    head, rest = MIXED.split("[workflows.minimal_agent]", 1)
    todo = rest[
        rest.index("[workflows.todo_runner]") : rest.index("[workflows.todo_detail_runner]")
    ]
    return head + todo


def test_only_used_workflow_table_is_required(mixed):
    # 使うワークフローのテーブルだけでよい。無いワークフローは引いた時点で ValueError（パス付き）
    mixed.write_text(_only_todo_runner(), encoding="utf-8")
    config = load(mixed)
    assert set(config.workflows) == {"todo_runner"}
    assert config.resolve_component("todo_runner", "worker").alias == "sonnet"
    for call in (
        lambda: config.workflow("todo_detail_runner"),
        lambda: config.allowed_catalog("todo_detail_runner"),
        lambda: config.resolve_component("minimal_agent", "agent"),
    ):
        with pytest.raises(ValueError) as exc:
            call()
        assert str(mixed.resolve()) in str(exc.value)
        assert "[workflows." in str(exc.value)


def test_no_workflows_table_loads(mixed):
    head = MIXED.split("[workflows.minimal_agent]", 1)[0]
    mixed.write_text(head, encoding="utf-8")
    assert load(mixed).workflows == {}


def test_written_workflow_table_is_still_strict(mixed):
    # 書かれたテーブルは従来どおり検証し、未知のワークフロー名も弾く
    mixed.write_text(
        _only_todo_runner().replace("max_stagnant = 2", "max_stagnant = 0"), encoding="utf-8"
    )
    with pytest.raises(ValueError, match=r"workflows\.todo_runner\.max_stagnant"):
        load(mixed)
    mixed.write_text(_only_todo_runner() + "[workflows.other]\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"workflows\.other"):
        load(mixed)
