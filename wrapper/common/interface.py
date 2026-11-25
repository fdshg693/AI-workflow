"""コアの共通インターフェース。ワークフローはこの型だけを使い、SDK のメッセージ型を知らない。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:
    from common.validate import Checker

Access = Literal["read-only", "workspace-write"]
Status = Literal["success", "failed", "timeout", "limit_exceeded"]
EventKind = Literal["text", "tool", "result"]
STATUSES: frozenset[str] = frozenset({"success", "failed", "timeout", "limit_exceeded"})
ACCESSES: frozenset[str] = frozenset({"read-only", "workspace-write"})


@dataclass(frozen=True)
class AgentEvent:
    """進捗。text はエージェントの発話、tool はツール呼び出し（text にツール名）、result は終了の要約。"""

    kind: EventKind
    text: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentRequest:
    """1 回の実行。run() は常に新しいセッション・スレッドで実行する（resume しない）。

    - system_prompt: capabilities.system_prompt が "prepend" のコアには、共通層が prompt の先頭に入れたうえで None を渡す
    - limits / options / core_config / provider: 各コアの parse_* が返した値をそのまま渡す
    - protected_paths: 書き換え・読み取りをさせないファイル。pre-deny のコアは事前に拒否する。どのコアでも共通層が事後検査する
    - timeout_seconds は共通層が強制するので、コアは見なくてよい
    """

    prompt: str
    system_prompt: str | None
    workdir: Path
    access: Access
    alias: str
    model_id: str
    limits: Any
    options: Any = None
    core_config: Any = None
    provider: Any = None
    protected_paths: tuple[Path, ...] = ()
    timeout_seconds: float | None = None
    on_event: Callable[[AgentEvent], None] | None = None

    def emit(self, kind: EventKind, text: str, **data: Any) -> None:
        if self.on_event is not None:
            self.on_event(AgentEvent(kind, text, data))


@dataclass(frozen=True)
class AgentResult:
    """正規化した結果。SDK 固有の終了理由は terminal_reason、そのほかは extra に残す。

    - model: SDK が返した解決後のモデル ID（取れなければ None。ログには指定 ID も残る）
    - usage: トークン数（input / output / total など、取れたものだけ）
    - violations: 共通層が事後検査で見つけて元に戻した保護ファイル（コアは設定しない）
    """

    status: Status
    terminal_reason: str = ""
    session_id: str | None = None
    model: str | None = None
    num_turns: int | None = None
    usage: dict[str, int] = field(default_factory=dict)
    cost_usd: float | None = None
    text: str = ""
    extra: dict[str, Any] = field(default_factory=dict)
    violations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"不明な status: {self.status!r}（{', '.join(sorted(STATUSES))}）")


@dataclass(frozen=True)
class CoreCapabilities:
    """コアごとの能力差。値の根拠は plans/multi-agent-wrapper/progress/01-research-results.md。

    - can_disable_shell: シェル系ツールを確実に外せるか
    - protection: "pre-deny" はフック等で保護ファイルへのアクセスを事前に拒否できる。"post-check" は共通層の事後検査だけ
    - system_prompt: "native" は SDK にシステムプロンプトを渡せる。"prepend" は共通層がプロンプトの先頭に入れる
    - tool_guidance: ワークフローがプロンプトに足してよい、そのコア向けのツールの使い方（1〜2 行。空でもよい）
    """

    can_disable_shell: bool
    protection: Literal["pre-deny", "post-check"]
    system_prompt: Literal["native", "prepend"]
    tool_guidance: str = ""


@runtime_checkable
class Core(Protocol):
    """コア（`cores/<name>/` の `CORE`）が満たす形。

    parse_* は設定ファイルのうちコア固有の部分を検証して、コアが run() で使う値に変える。
    未知のキーは checker.fail で止める（coding-conventions §2）。テーブルが無いときは空の dict が渡る。
    - parse_config: `[cores.<name>]`
    - parse_provider: `[providers.<p>]`（このコアのエイリアスが provider = "<p>" で参照しているもの）
    - parse_limits: コンポーネントの `limits.<name>`（必須。キー名と単位はコアが決める）
    - parse_options: コンポーネントの `options.<name>`
    """

    name: str
    capabilities: CoreCapabilities

    def parse_config(self, raw: dict, checker: Checker, key: str) -> Any: ...

    def parse_provider(self, raw: dict, checker: Checker, key: str) -> Any: ...

    def parse_limits(self, raw: dict, checker: Checker, key: str) -> Any: ...

    def parse_options(self, raw: dict, checker: Checker, key: str) -> Any: ...

    async def run(self, request: AgentRequest) -> AgentResult: ...
