import asyncio
import json
import io
from contextlib import redirect_stdout
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import run_agent

class RunTests(unittest.TestCase):
    def test_host_passes_resolved_model_and_limits(self):
        with tempfile.TemporaryDirectory() as directory:
            config = SimpleNamespace(log_dir=directory, owner="o", repo="r", base_branch="main", model="resolved", model_alias="alias", max_turns=3, max_budget_usd=2, agent_timeout_seconds=10, container_timeout_seconds=20, container_memory="2g", container_cpus="2", container_pids_limit=100, image="image")
            with patch.object(run_agent.subprocess, "run", return_value=SimpleNamespace(stdout="", stderr="", returncode=0)) as run:
                run_agent.run_container({"number": 1}, "token", "api", config)
            cmd = run.call_args.args[0]
            for item in ("SANDBOX_MODEL=resolved", "SANDBOX_MODEL_ALIAS=alias", "SANDBOX_MAX_BUDGET_USD=2", "SANDBOX_AGENT_TIMEOUT_SECONDS=10"):
                self.assertIn(item, cmd)
            self.assertNotIn("token", cmd)

    def test_result_error_and_timeout_record(self):
        import claude_agent_sdk as sdk
        async def messages(**kwargs):
            yield sdk.SystemMessage(subtype="init", data={"model": "actual", "session_id": "session"})
            yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=True, num_turns=1, session_id="session", total_cost_usd=0.1)
        with patch.object(sdk, "query", messages), redirect_stdout(io.StringIO()) as output:
            result = asyncio.run(run_agent._run_agent_query("prompt", Path("."), "id", 2, 1.0, 1, "alias"))
        self.assertEqual(result[0], "error")
        record = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual((record["session_id"], record["init_model"]), ("session", "actual"))

        async def slow(**kwargs):
            yield sdk.SystemMessage(subtype="init", data={"session_id": "session"})
            await asyncio.sleep(1)
        with patch.object(sdk, "query", slow), redirect_stdout(io.StringIO()) as output:
            with self.assertRaises(TimeoutError):
                asyncio.run(run_agent._run_agent_query("prompt", Path("."), "id", 2, 1.0, 0.01, "alias"))
        record = json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual((record["terminal_reason"], record["session_id"]), ("timeout", "session"))
