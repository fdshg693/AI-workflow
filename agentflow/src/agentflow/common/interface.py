"""コアの共通インターフェース。ワークフローはこの型だけを使い、SDK のメッセージ型を知らない。"""

from __future__ import annotations

import importlib.util
import inspect
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Literal, TypeVar

if TYPE_CHECKING:
    from agentflow.common.validate import Checker

# full は、そのマシンの利用者と同じ道具と設定（シェル、スキル、利用者とプロジェクトの設定）を渡す。使うかどうかは
# 呼び出すワークフローがコードで決め、設定ファイルやコマンドラインからは広げられないようにする。
Access = Literal["read-only", "workspace-write", "full"]
Status = Literal["success", "failed", "timeout", "limit_exceeded"]
EventKind = Literal[
    "text", "tool", "tool_result", "result", "session", "final", "question", "answer"
]
# 指示や上限ではなく、サービス側の都合で失敗したときの種類。呼び出し側が「待つ・止める」を決めるのに使う。
ErrorKind = Literal["usage_limit", "overloaded", "auth"]
STATUSES: frozenset[str] = frozenset({"success", "failed", "timeout", "limit_exceeded"})


ConfigT = TypeVar("ConfigT")
ProviderT = TypeVar("ProviderT")
LimitsT = TypeVar("LimitsT")
OptionsT = TypeVar("OptionsT")


@dataclass(frozen=True)
class AgentEvent:
    """進捗。text はエージェントの発話、tool はツール呼び出し（text にツール名）、tool_result はその結果
    （text にツール名）、result は終了の要約。

    tool の data["input"] は何に対して呼んだか。コアは受け取った入力を加工せずに渡し、共通層が 1 行の短い
    要約（文字列）にしてから先へ流す。入力が無い・空なら、共通層から先のイベントには "input" が無い。
    tool_result の data は "output"（結果の文字列。空のこともある）と "is_error"（失敗したか）。コアが文字列にして
    渡し、共通層が短い 1 行に縮めてから先へ流す。結果が空でも流す（届いていないことと見分けるため）。
    result の data["status"] は AgentResult.status と同じ値。
    final は最後の応答（AgentResult.text）。共通層が run() の後に、空でなければ 1 回だけ流す（コアは流さない）。
    同じ文が text としても流れているので、両方を表示すると重複する。
    question・answer は、エージェントから起動者への質問とその答え（時間切れ・取り消しを含む）。共通層が置き場
    （common/ask.py）を見て流す（コアは流さない）。data["question"] は ask.Question、answer の data["answer"] は
    ask.Answer。
    """

    kind: EventKind
    text: str
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AskTool:
    """起動者に質問するツールを配る、stdio の MCP サーバーの起動方法。コアは自分の SDK の設定の形に直して渡す。

    - server / tool: MCP サーバーとツールの名前
    - timeout_seconds: ツールの呼び出し 1 回を、コアが切らずに待つ秒数（質問の期限より長い）
    """

    server: str
    tool: str
    command: str
    args: tuple[str, ...]
    timeout_seconds: float


@dataclass(frozen=True)
class AgentRequest(Generic[ConfigT, ProviderT, LimitsT, OptionsT]):
    """1 回の実行。run() は常に新しいセッション・スレッドで実行する（resume しない）。

    - system_prompt: capabilities.system_prompt が "prepend" のコアには、共通層が prompt の先頭に入れたうえで None を渡す
    - limits / options / core_config / provider: 各コアの parse_limits / parse_options / parse_config / parse_provider
      が返した値をそのまま渡す（型は Core の型引数）
    - protected_paths: 書き換え・読み取りをさせないファイル。pre-deny のコアは事前に拒否する。どのコアでも共通層が事後検査する
    - writable_paths: 書き込みを許す範囲（ファイルか、その下すべてを許すディレクトリ）。None なら制限しない。
      空の tuple はどこにも書かせない。読み取りは制限しない。capabilities.write_scope が True のコアにだけ渡る
    - readable_paths: 読み取り（検索・一覧を含む）を許す範囲。書き方は writable_paths と同じで、None なら制限しない。
      capabilities.read_scope が True のコアにだけ渡る
    - timeout_seconds は共通層が強制するので、コアは見なくてよい
    - log_dir: ログディレクトリ（agent.jsonl の親）。コアが専用 home など自分の記録を置くときはこの下に置く
      （common.paths.core_home(request.log_dir, "<name>_home")）。None なら既定のログディレクトリ
    - ask: 起動者に質問するツール。None なら渡さない。capabilities.ask が True のコアにだけ渡る
    - answer_schema: 最後の答えの形（JSON Schema）。None なら自由文。capabilities.answer_schema が True のコアにだけ渡る
    - denied_commands: access="full" のシェルで、コアが決めた禁止コマンドに加えて拒否するコマンド。語の並び
      （例: ("mytool", "answer")）で、並びの先頭がコマンド名、残りが引数の中に続けて現れたら拒否する
    """

    prompt: str
    system_prompt: str | None
    workdir: Path
    access: Access
    alias: str
    model_id: str
    limits: LimitsT
    options: OptionsT | None = None
    core_config: ConfigT | None = None
    provider: ProviderT | None = None
    protected_paths: tuple[Path, ...] = ()
    writable_paths: tuple[Path, ...] | None = None
    readable_paths: tuple[Path, ...] | None = None
    timeout_seconds: float | None = None
    on_event: Callable[[AgentEvent], None] | None = None
    log_dir: Path | None = None
    ask: AskTool | None = None
    answer_schema: Mapping[str, Any] | None = None
    denied_commands: tuple[tuple[str, ...], ...] = ()

    def emit(self, kind: EventKind, text: str, **data: Any) -> None:
        if self.on_event is not None:
            self.on_event(AgentEvent(kind, text, data))


@dataclass(frozen=True)
class AgentResult:
    """正規化した結果。SDK 固有の終了理由は terminal_reason、そのほかは extra に残す。

    - model: SDK が返した解決後のモデル ID（取れなければ None。ログには指定 ID も残る）
    - usage: トークン数（input / output / total など、取れたものだけ）。`total_tokens` はキャッシュの読み取りを
      含める（コアの間で使用量を比べ、`max_total_tokens` を同じ意味にするため）。SDK・CLI の合計が含まないなら
      コアが足す
    - violations: 共通層が事後検査で見つけて元に戻した保護ファイル（コアは設定しない）
    - error_kind: status="failed" の理由がサービス側にあると分かったときだけ入れる。usage_limit は利用上限
      （待てば直る。request.limits の超過は status="limit_exceeded" で、これとは別）、overloaded は過負荷
      （間隔を空けてやり直す）、auth は認証（待っても直らない）。見分けられないコアは None のまま
    - retry_at: usage_limit が解ける時刻（Unix 秒）。分からなければ None
    - answer: request.answer_schema の形に合うと確かめられた答え。求めていない・得られなかったなら None
    - answer_error: 答えを求めたのに得られなかった理由。status とは別で、作業が終わっていれば status は "success" のまま。
      聞き直すか失敗にするかは使う側が決める（書き込む役で聞き直すと、作業が二重になることがある）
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
    error_kind: ErrorKind | None = None
    retry_at: int | None = None
    answer: Any = None
    answer_error: str | None = None

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"不明な status: {self.status!r}（{', '.join(sorted(STATUSES))}）")


@dataclass(frozen=True)
class CoreCapabilities:
    """コアごとの能力差。各コアの動作確認状況は cores/AGENTS.md を参照。

    - can_disable_shell: シェル系ツールを確実に外せるか
    - protection: "pre-deny" はフック等で保護ファイルへのアクセスを事前に拒否できる。"post-check" は共通層の事後検査だけ
    - system_prompt: "native" は SDK にシステムプロンプトを渡せる。"prepend" は共通層がプロンプトの先頭に入れる
    - write_scope: request.writable_paths の外への書き込みを事前に拒否できるか。False のコアに指定すると共通層がエラーにする
    - read_scope: request.readable_paths の外の読み取りを事前に拒否できるか。扱いは write_scope と同じ
    - tool_guidance: ワークフローがプロンプトに足してよい、そのコア向けのツールの使い方（1〜2 行。空でもよい）
    - ask: request.ask の MCP サーバーをエージェントに渡せるか。False のコアに指定すると共通層がエラーにする
    - full_access: access="full" に対応するか。False のコアに指定すると、黙って狭い権限で動かさず共通層がエラーにする
    - answer_schema: request.answer_schema の形で答えさせられるか。False のコアに指定すると共通層がエラーにする
    """

    can_disable_shell: bool
    protection: Literal["pre-deny", "post-check"]
    system_prompt: Literal["native", "prepend"]
    tool_guidance: str = ""
    write_scope: bool = False
    read_scope: bool = False
    ask: bool = False
    full_access: bool = False
    answer_schema: bool = False


# 契約のメソッド。サブクラスが上書きするとき、引数の名前・種類はここと同じでなければならない。
_CONTRACT_METHODS = (
    "parse_config",
    "parse_provider",
    "parse_limits",
    "parse_options",
    "call_cost_cap",
    "run",
)


class Core(ABC, Generic[ConfigT, ProviderT, LimitsT, OptionsT]):
    """コア（`cores/<name>/` の `CORE`）の契約。全コアと `FakeCore` はこれを継承する。

    型引数は parse_* の戻り値で、同じ値が AgentRequest の同名フィールドに入って run() に渡る:
    `class ClaudeCore(Core[dict, ClaudeProvider, ClaudeLimits, ClaudeOptions])`。

    属性（`check_core()` が登録時に検査する）
    - name: 空でない識別子。`common/registry.py` の登録名・`cores/<name>/` のフォルダ名と同じ
    - capabilities: `CoreCapabilities`。共通層とワークフローはこれを見て振る舞いを変えるので、実装と食い違わせない
    - requires_provider: True なら、このコアのエイリアスに provider が無いと設定の読み込みで止める（既定 False）
    - sdk_module / sdk_extra: Python の SDK を extra で入れるコアは、run() で import する SDK のトップレベル名と
      extra 名を書く（両方か、両方 None）。missing_dependency() が起動時の検査に使う。
      Node のブリッジ・CLI のバイナリを使うコアは None のまま（依存は run() の中で確かめる）

    parse_*（設定ファイルのうちコア固有の部分を検証し、run() で使う値に変える）
    - 渡る raw はテーブル（dict）。テーブルが無いときは空の dict
    - 未知のキーは checker.fail で止める（coding-conventions §2）。エラーは必ず checker.fail で出す
    - 戻り値は不変にする（frozen dataclass か、キーを持たないなら空の dict / None）。
      parse_limits の戻り値は dict か dataclass（CLI の上書き `Resolved.with_limit` が差し替えるため）
    - parse_config: `[cores.<name>]`
    - parse_provider: `[providers.<p>]`（このコアのエイリアスが provider = "<p>" で参照しているもの）。
      プロバイダに対応しないコアは、理由と代わりの認証方法を添えて checker.fail する
    - parse_limits: コンポーネントの `limits.<name>`。暴走を止める上限なので必須（空なら checker.fail）。
      キー名と単位はコアが決め、`config.example.toml` のコメントに書く
    - parse_options: コンポーネントの `options.<name>`

    call_cost_cap()（任意）
    - 1 回の呼び出しの費用の上限（USD）を、parse_limits の戻り値から返す。複数の呼び出しを合わせた上限を守るのに使う
    - 上限で必ず止まり、かかった額を `AgentResult.cost_usd` で返すコアだけが上書きする。既定は None（分からない）

    run()
    - SDK は run() の中で遅延 import し、無ければ extra 名を添えた RuntimeError にする（モジュールの import で SDK を要求しない）
    - 1 回の呼び出しは常に新しいセッション・スレッドで実行する（resume しない）
    - request.access を守る（read-only なら書き込みツールを渡さない・拒否する）。シェルを外せないなら capabilities に出す
    - capabilities.full_access なら、access="full" でシェル・スキル・サブエージェント・Web と、利用者とプロジェクトの設定を
      使わせる。確認待ちで止まらせず、許可していないツールは拒否する。push など外へ書き込むコマンドと
      request.denied_commands を拒否する（うっかりを防ぐもので、安全の境界ではない）
    - capabilities.answer_schema なら request.answer_schema の形で答えさせ、合うものだけを AgentResult.answer に入れる。
      得られなければ answer_error に理由を入れ、それだけを理由に status を failed にしない
    - capabilities.protection == "pre-deny" なら request.protected_paths へのアクセスを事前に拒否する
    - capabilities.write_scope なら request.writable_paths の外への書き込みを事前に拒否する（読み取りは許す）
    - capabilities.read_scope なら request.readable_paths の外の読み取り・検索を事前に拒否する
    - capabilities.ask なら request.ask の MCP サーバーを渡し、呼び出しを ask.timeout_seconds まで待つ。
      許可するのはこのツールだけで、ほかのツールの権限は変えない
    - capabilities.system_prompt == "native" なら request.system_prompt を SDK に渡す（"prepend" なら常に None が来る）
    - 上限（request.limits）を超えたら止めて status="limit_exceeded" を返す
    - タイムアウトは共通層が強制する。キャンセルは握りつぶさず再送出し、SDK の後始末は遮蔽したスコープで行う
    - 進捗は request.emit で流す（発話は "text"、ツール呼び出しは "tool" でツール名、終了の要約を流すなら "result"）
    - "result" には status=（返す AgentResult.status と同じ値）を付ける。"final" は共通層が流すので、コアは流さない
    - "tool" にはツールの入力を加工せずに input= で付ける（要約は共通層がする。無ければ None か省略）。
      ただしファイルの差分の本文など、対象を表さない大きな中身しか無いときは、対象（パスなど）だけを渡す
    - ツールの結果が届いたら "tool_result" をツール名で流し、output=（結果を 1 つの文字列にしたもの）と is_error= を
      付ける。空でも流す。文字の部分をつなぎ、画像などは種類名（`[image]`）に置き換え、構造しか無い結果は JSON にする。
      長さは縮めない（共通層がする）
    - session ID が分かれば request.emit("session", "", session_id=ID) で通知する（任意、変更時は再通知）
    - AgentResult.violations は設定しない（共通層が事後検査で入れる）。SDK 固有の情報は terminal_reason / extra に入れる
    - SDK の異常（結果が来ないなど）は status="failed" で返す。設定・認証の不備は例外でよい
    """

    name: str
    capabilities: CoreCapabilities
    requires_provider: bool = False
    sdk_module: str | None = None
    sdk_extra: str | None = None

    def missing_dependency(self) -> str | None:
        """SDK が入っていなければ extra 名を返す（入っている・extra を使わないコアは None）。

        ワークフローの起動時（エージェントを呼ぶ前）に共通層が呼ぶ。SDK は import せず find_spec で確かめる。
        """
        if self.sdk_module is None or self.sdk_extra is None:
            return None
        try:
            found = importlib.util.find_spec(self.sdk_module) is not None
        except (ImportError, ValueError):  # sys.modules に None が入っているときなど
            found = False
        return None if found else self.sdk_extra

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for method in _CONTRACT_METHODS:
            impl = cls.__dict__.get(method)
            if impl is None:
                continue
            base = getattr(Core, method)
            if _params(impl) != _params(base):
                raise TypeError(
                    f"{cls.__qualname__}.{method} の引数が契約と違います: "
                    f"{_params(impl)}（契約: {_params(base)}）"
                )
            if inspect.iscoroutinefunction(impl) != inspect.iscoroutinefunction(base):
                kind = "async def" if inspect.iscoroutinefunction(base) else "def"
                raise TypeError(f"{cls.__qualname__}.{method} は {kind} で定義してください")

    @abstractmethod
    def parse_config(self, raw: dict, checker: Checker, key: str) -> ConfigT: ...

    @abstractmethod
    def parse_provider(self, raw: dict, checker: Checker, key: str) -> ProviderT: ...

    @abstractmethod
    def parse_limits(self, raw: dict, checker: Checker, key: str) -> LimitsT: ...

    @abstractmethod
    def parse_options(self, raw: dict, checker: Checker, key: str) -> OptionsT: ...

    def call_cost_cap(self, limits: LimitsT) -> float | None:
        """1 回の呼び出しの費用の上限（USD）。None は分からない。"""
        del limits
        return None

    @abstractmethod
    async def run(
        self, request: AgentRequest[ConfigT, ProviderT, LimitsT, OptionsT]
    ) -> AgentResult: ...


def _params(func: Callable[..., Any]) -> tuple[tuple[str, Any], ...]:
    return tuple((p.name, p.kind) for p in inspect.signature(func).parameters.values())


def check_core(core: object, expected_name: str | None = None) -> Core:
    """登録時の検査。Core の継承と属性（name / capabilities）を確かめて、そのまま返す。"""
    where = f"{type(core).__module__}.{type(core).__qualname__}"
    if not isinstance(core, Core):
        raise TypeError(f"{where} は common.interface.Core を継承していません")
    name = getattr(core, "name", None)
    if not isinstance(name, str) or not name.isidentifier():
        raise TypeError(f"{where}.name は空でない識別子が必要です: {name!r}")
    if expected_name is not None and name != expected_name:
        raise TypeError(f"{where}.name が登録名と違います: {name!r}（登録名: {expected_name!r}）")
    if not isinstance(getattr(core, "capabilities", None), CoreCapabilities):
        raise TypeError(f"{where}.capabilities は CoreCapabilities が必要です")
    if (getattr(core, "sdk_module", None) is None) != (getattr(core, "sdk_extra", None) is None):
        raise TypeError(f"{where}.sdk_module と sdk_extra は両方書くか、両方 None にしてください")
    return core
