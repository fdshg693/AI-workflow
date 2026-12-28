"""config.example.toml が、全ワークフローと本物のコアで読めることのテスト。"""

import pytest

from agentflow.common.config import load_config
from agentflow_workflows.command import PACKAGE_ROOT
from agentflow_workflows.entries import workflow_specs

EXAMPLE = PACKAGE_ROOT / "config.example.toml"


def test_example_loads():
    # 見本は本物の登録表（cores.claude）で読む。SDK は run() まで import しないので extra は要らない
    config = load_config(EXAMPLE, workflows=workflow_specs())
    assert config.catalog.default_id == "sonnet"
    assert config.catalog.is_allowed("fable")
    assert config.catalog.get("haiku").core == "claude"
    assert "`opus`" in config.catalog.prompt_block()
    assert config.workflow("todo_runner").settings == {"max_iterations": 20, "max_stagnant": 3}
    resolved = config.resolve_component("minimal_agent", "agent")
    assert resolved.alias == "sonnet"
    assert (resolved.limits.max_turns, resolved.limits.max_budget_usd) == (5, 5.0)
    assert resolved.timeout_seconds == 1800


@pytest.mark.parametrize(
    ("core", "alias", "provider", "runner_tokens"),
    [
        ("cursor", "cursor-composer", None, 200000),
        ("copilot", "copilot-byok", "copilot-openai", 200000),
        ("copilot_cli", "copilot-haiku", None, 1000000),
        ("cline", "cline-glm", "cline-pass", 1000000),
        ("agy", "agy-helium", None, 500000),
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
    config = load_config(path, workflows=workflow_specs())
    for workflow, settings in config.workflows.items():
        if workflow == "plan_runner":  # 権限 full の要る役があり、今は claude だけで動く
            continue
        for component in settings.components:
            resolved = config.resolve_component(workflow, component, cli_model=alias)
            assert resolved.core.name == core
            assert resolved.model.provider == provider
            # minimal_agent は 1 回の問い合わせなので、どのコアも 20 万のまま
            expected = 200000 if workflow == "minimal_agent" else runner_tokens
            assert resolved.limits.max_total_tokens == expected
