"""テスト用のコア。台本（FakeStep の列）どおりにファイルを書き、決まった AgentResult を返す。

ワークフローのテストでは Registry(cores={"fake": FakeCore(...)}) を load_config に渡して使う。
実 API は呼ばない（coding-conventions §8）。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import anyio
import anyio.to_thread

from agentflow.common.ask_mcp import server_from_args
from agentflow.common.interface import AgentRequest, AgentResult, Core, CoreCapabilities
from agentflow.common.validate import Checker

_LIMIT_KINDS = {"int": True, "float": False}


@dataclass
class FakeStep:
    """1 回の run() でする動作。

    - asks: 質問ツールの引数を順に渡し、答えを待つ（ほかの動作より先。返った文は FakeCore.replies に残る）
    - writes: workdir 相対パス → 書く内容（None なら削除）
    - events: (kind, text) を順に on_event へ流す
    - result: 返す結果（raise_exc があればそちらを優先）
    - delay: 結果を返す前に待つ秒数（タイムアウトのテスト用）
    - action: request を受け取って任意の処理をする（writes の後に呼ぶ）
    """

    writes: dict[str, str | None] = field(default_factory=dict)
    events: list[tuple[str, str]] = field(default_factory=list)
    result: AgentResult = field(
        default_factory=lambda: AgentResult(status="success", terminal_reason="end_turn")
    )
    delay: float = 0.0
    raise_exc: BaseException | None = None
    action: Callable[[AgentRequest], None] | None = None
    asks: list[dict[str, Any]] = field(default_factory=list)


class FakeCore(Core[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]):
    """limit_keys は `limits.<name>` に許すキーと型（"int" / "float"）。全部必須として検証する。

    `max_budget_usd` を入れると、1 回の費用の上限を持つコア（claude と同じ）として振る舞う。
    """

    def __init__(
        self,
        steps: list[FakeStep] | None = None,
        *,
        name: str = "fake",
        capabilities: CoreCapabilities | None = None,
        limit_keys: dict[str, str] | None = None,
        config_keys: frozenset[str] = frozenset(),
        provider_keys: frozenset[str] = frozenset(),
        option_keys: frozenset[str] = frozenset(),
    ):
        self.name = name
        self.capabilities = capabilities or CoreCapabilities(
            can_disable_shell=True,
            protection="post-check",
            system_prompt="native",
            ask=True,
            full_access=True,
            answer_schema=True,
        )
        self.steps = list(steps or [])
        self.limit_keys = dict(limit_keys if limit_keys is not None else {"max_turns": "int"})
        self.config_keys = config_keys
        self.provider_keys = provider_keys
        self.option_keys = option_keys
        self.requests: list[AgentRequest] = []
        self.replies: list[str] = []

    # --- 設定の検証 ---
    def parse_config(self, raw: dict, checker: Checker, key: str) -> dict[str, Any]:
        return dict(checker.table(raw, key, self.config_keys))

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> dict[str, Any]:
        return dict(checker.table(raw, key, self.provider_keys))

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> dict[str, Any]:
        checker.table(raw, key, set(self.limit_keys))
        return {
            k: checker.positive(raw.get(k), f"{key}.{k}", _LIMIT_KINDS[kind])
            for k, kind in self.limit_keys.items()
        }

    def parse_options(self, raw: dict, checker: Checker, key: str) -> dict[str, Any]:
        return dict(checker.table(raw, key, self.option_keys))

    def call_cost_cap(self, limits: dict[str, Any]) -> float | None:
        return limits.get("max_budget_usd")

    # --- 実行 ---
    async def run(self, request: AgentRequest) -> AgentResult:
        self.requests.append(request)
        if not self.steps:
            raise AssertionError("FakeCore: 台本の手順が残っていません")
        step = self.steps.pop(0)
        if step.asks:
            assert request.ask is not None, "FakeCore: 質問ツールが渡されていません"
            # プロセスは起動せず、同じ引数で作ったサーバーに直接聞く（-P -m <モジュール> の後が引数）
            server = server_from_args(list(request.ask.args[3:]))
            for arguments in step.asks:
                text, _ = await anyio.to_thread.run_sync(
                    server.ask, arguments, abandon_on_cancel=True
                )
                self.replies.append(text)
        for rel, content in step.writes.items():
            path = request.workdir / rel
            if content is None:
                path.unlink(missing_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
        if step.action is not None:
            step.action(request)
        for kind, text in step.events:
            request.emit(kind, text)  # type: ignore[arg-type]
        if step.delay:
            await anyio.sleep(step.delay)
        if step.raise_exc is not None:
            raise step.raise_exc
        return step.result
