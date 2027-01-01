"""反復ワークフローの起動単位の記録（実行 ID・実行ディレクトリ）。

起動ごとに run_id を振り、`<log_file の親>/runs/<run_id>/` に次を残す。

- meta.json: 起動条件（目標・argv・workdir・設定のハッシュ・Git の位置・上限・続きにあたる前の run_id）と
  終わり方（exit_code・stop_reason・合計）。やり直しを待っている間だけ waiting（理由と再開の予定時刻）
- events.jsonl: エージェントの進捗イベント（1 行 1 件。ts / iteration / kind / text。
  入力のあるツール呼び出しには、その要約の input も。ツールの結果には、縮めた output と is_error も）
- asks/: エージェントからの質問と承認の依頼、その答え（質問を有効にした実行だけ。common/ask.py）
- iterations/NN/: before/（prepare の前の state）・agent/（エージェント直後）・after/（after_run の後）の写しと、
  prompt.md・system_prompt.md・result.json（`--fix-final-verify` の修正反復なら `fix_final_verify: true`）、`--commit` のときは commit.json、`--verify` のときは verify.json・verify.log、
  エージェントを呼ばずに止まった回（prepare が止めた・承認の答えが無い）は stop.json（{"reason": "all_done" | "prepare_stopped" | "awaiting_approval"}）、
  `--wait` でやり直した回は retries.jsonl（やり直す前に失敗した呼び出し。result.json と prompt.md は最後の呼び出しだけ）

agent.jsonl の各行には run_id / iteration が入り（RunContext）、この記録と結び付く。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from agentflow.common.ask import ASKS_DIR, RunLock
from agentflow.common.interface import AgentEvent, AgentResult
from agentflow.common.paths import default_log_file, prepare_log_dir

if TYPE_CHECKING:
    from agentflow.common.verify import VerifyResult

StopReason = Literal[
    "all_done",
    "prepare_stopped",
    "agent_failed",
    "stagnant",
    "max_iterations",
    "max_cost",
    "max_minutes",
    "max_steps",
    "commit_failed",
    "awaiting_approval",
    "cancelled",
    "error",
]
Snapshot = Literal["before", "agent", "after"]
SNAPSHOTS: tuple[Snapshot, ...] = ("before", "agent", "after")

# 実行ディレクトリのレイアウト。書く側（RunRecorder）と読む側（runs.py）で共有する。
META_FILE = "meta.json"
EVENTS_FILE = "events.jsonl"
ITERATIONS_DIR = "iterations"
PROMPT_FILE = "prompt.md"
SYSTEM_PROMPT_FILE = "system_prompt.md"
RESULT_FILE = "result.json"
COMMIT_FILE = "commit.json"  # Step3（--commit）で書く
VERIFY_FILE = "verify.json"  # --verify のときだけ。要約（ok・コマンドごとの終了コード・出力の末尾）
VERIFY_LOG_FILE = "verify.log"  # --verify のときだけ。全出力
STOP_FILE = "stop.json"  # エージェントを呼ばずに止まった回だけ。{"reason": ...}
RETRIES_FILE = "retries.jsonl"  # --wait でやり直した回だけ。1 行が、やり直す前の呼び出し 1 回の結果


@dataclass(frozen=True)
class RunContext:
    """run_agent が agent.jsonl の行に入れる値。"""

    run_id: str
    iteration: int | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(ts: datetime) -> str:
    return ts.isoformat(timespec="seconds")


def new_run_id(workflow: str, now: datetime | None = None) -> str:
    """`YYYYMMDDTHHMMSSZ-<workflow>-<4 桁の 16 進>`（UTC）。名前順が時刻順になる。"""
    ts = (now or _now()).astimezone(timezone.utc)
    return f"{ts:%Y%m%dT%H%M%SZ}-{workflow}-{secrets.token_hex(2)}"


def runs_dir(log_file: Path | None = None) -> Path:
    """実行ディレクトリの親（`<log_file の親>/runs`）。"""
    return (log_file or default_log_file()).parent / "runs"


def git_info(workdir: Path) -> dict[str, str | None] | None:
    """workdir が Git 管理下なら HEAD・ブランチ・共通 Git ディレクトリを返す。管理外なら None。"""

    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(
                ["git", "-C", str(workdir), *args],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    common_dir = git("rev-parse", "--path-format=absolute", "--git-common-dir")
    if common_dir is None:
        return None
    return {
        "head": git("rev-parse", "--verify", "-q", "HEAD"),  # コミットが無いリポジトリでは None
        "branch": git("symbolic-ref", "--short", "-q", "HEAD"),  # detached HEAD では None
        "common_dir": common_dir,
    }


def _real(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path.absolute()


def _sha256(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", "utf-8")


def _replace_json(path: Path, data: Any) -> None:
    """書き終えてから置き換える。動いている間に別のプロセスが読んでも、書きかけを見せない。"""
    temp = path.with_name(f".{path.name}.tmp")
    _write_json(temp, data)
    for _ in range(20):  # Windows では、ほかのプロセスが読んでいる間は置き換えられない
        try:
            os.replace(temp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(temp, path)


class RunRecorder:
    """1 回の起動の記録。ワークフローの run() が作って run_loop(recorder=) に渡す。

    run_loop が start / iteration ごとの記録 / finish を呼ぶ。ファイルの書き込みに失敗したら例外のまま止める。
    """

    def __init__(
        self,
        workflow: str,
        *,
        goal: str,
        workdir: Path,
        state_files: Sequence[str],
        config_path: Path | None = None,
        argv: Sequence[str] | None = None,
        log_file: Path | None = None,
        run_id: str | None = None,
        configured_models: Mapping[str, str] | None = None,
        resume_note: str | None = None,
    ):
        """configured_models は、設定から解決したコンポーネントごとのエイリアス（タスクの model と
        --model を除く。--model で上書きした実行では渡さない）。runs show が実際に使ったモデルと比べる。

        resume_note は、前の実行の続きから始めるときだけ渡す短い説明（続きかどうかは使う側が state から決める）。
        渡すと start() が続きにあたる前の実行を探して resumed_from に残し、この説明を添えて表示する。
        """
        self.workflow = workflow
        self.run_id = run_id or new_run_id(workflow)
        self.run_dir = runs_dir(log_file) / self.run_id
        self.workdir = workdir
        self.state_files = tuple(state_files)
        self._resume_note = resume_note
        self._meta: dict[str, Any] = {
            "run_id": self.run_id,
            "workflow": workflow,
            "goal": goal,
            "argv": list(argv) if argv is not None else None,
            "workdir": str(workdir),
            "config": {
                "path": str(config_path) if config_path else None,
                "sha256": _sha256(config_path),
            },
            "log_dir": str(self.run_dir.parent.parent),
            "git": None,
            "state_files": list(self.state_files),
            "limits": {},
            "components": {},
            "configured_models": dict(configured_models) if configured_models is not None else None,
            "resumed_from": None,
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "stop_reason": None,
            "error": None,
            "totals": {"iterations": 0, "cost_usd": None, "usage": {}},
        }
        self._iteration: int | None = None
        self._last_call: dict[str, Any] = {}
        self._last_result: dict[str, Any] = {}
        self._counted: int | None = None  # 合計の反復数に入れた最後の反復
        self._cost_known = True
        self._lock: RunLock | None = None  # 質問を有効にした実行だけ

    # --- 起動と終了 ---
    @property
    def asks_dir(self) -> Path:
        return self.run_dir / ASKS_DIR

    def start(self, *, ask: bool = False, **limits: float) -> None:
        """実行ディレクトリと meta.json（開始時点）を作り、run_id を表示する。

        ask（質問を有効にした実行）なら、質問の置き場を作り、finish() まで実行が生きている印を持つ。
        """
        prepare_log_dir(self.run_dir.parent.parent)
        resumed_from = self._find_resumed_run()
        self.run_dir.mkdir(parents=True, exist_ok=False)
        if ask:
            self._lock = RunLock(self.asks_dir)
        self._meta.update(
            started_at=_iso(_now()),
            limits=limits,
            git=git_info(self.workdir),
            resumed_from=resumed_from,
        )
        self._write_meta()
        print(f"実行 ID: {self.run_id}（記録: {self.run_dir}）", flush=True)
        if resumed_from is not None:
            print(f"続き: {resumed_from}（{self._resume_note}）", flush=True)

    def _find_resumed_run(self) -> str | None:
        """resume_note があるとき、続きにあたる前の run_id を返す。

        同じログディレクトリの記録のうち、ワークフローと workdir の実パスが一致し、
        stop_reason が all_done 以外の最新のもの。続きから始めるのでないか、見つからないなら None。
        """
        if self._resume_note is None:
            return None
        workdir = _real(self.workdir)
        for run_dir in list_run_dirs_in(self.run_dir.parent):
            if run_dir.name == self.run_id:
                continue
            try:
                meta = read_meta(run_dir)
            except (OSError, ValueError):
                continue
            if meta.get("workflow") != self.workflow or meta.get("stop_reason") == "all_done":
                continue
            if meta.get("workdir") and _real(Path(meta["workdir"])) == workdir:
                return str(meta.get("run_id") or run_dir.name)
        return None

    def finish(
        self, exit_code: int | None, stop_reason: StopReason, error: str | None = None
    ) -> None:
        self._meta.pop("waiting", None)  # 待っている間に止められた実行
        self._meta.update(
            finished_at=_iso(_now()), exit_code=exit_code, stop_reason=stop_reason, error=error
        )
        self._write_meta()
        # 終わり方を書いた後に放す（読む側が、異常に消えたと取り違えない）
        if self._lock is not None:
            self._lock.release()
        print(
            f"実行 ID: {self.run_id} 終了（exit_code={exit_code} stop_reason={stop_reason}）",
            flush=True,
        )

    @property
    def meta(self) -> dict[str, Any]:
        return self._meta

    def _write_meta(self) -> None:
        _replace_json(self.run_dir / META_FILE, self._meta)

    # --- 反復 ---
    def iteration_dir(self, iteration: int) -> Path:
        return self.run_dir / ITERATIONS_DIR / f"{iteration:02d}"

    def begin_iteration(self, iteration: int) -> None:
        """prepare の前に呼ぶ。state ファイルを before/ に写す。"""
        self._iteration = iteration
        self.iteration_dir(iteration).mkdir(parents=True, exist_ok=True)
        self.snapshot("before")

    def snapshot(self, name: Snapshot) -> None:
        """今の反復のディレクトリの name/ に、存在する state ファイルを写す。"""
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        target = self.iteration_dir(self._iteration) / name
        target.mkdir(parents=True, exist_ok=True)
        for rel in self.state_files:
            source = self.workdir / rel
            if source.is_file():
                dest = target / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)

    def save_call(
        self,
        *,
        prompt: str,
        system_prompt: str | None,
        component: str,
        alias: str,
        core: str,
        fix_final_verify: bool = False,
        limits: Any = None,
    ) -> None:
        """実際に渡したプロンプトを書き、使ったコンポーネントを meta に足す。

        limits（コアの parse_limits の戻り値。CLI の上書き後）は result.json の `limits` に残す。

        fix_final_verify（最後の検証の修正反復）なら、result.json に `fix_final_verify: true` を残す。
        """
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        directory = self.iteration_dir(self._iteration)
        (directory / PROMPT_FILE).write_text(prompt, encoding="utf-8")
        if system_prompt is not None:
            (directory / SYSTEM_PROMPT_FILE).write_text(system_prompt, encoding="utf-8")
        self._meta["components"].setdefault(component, {"alias": alias, "core": core})
        self._last_call = {"component": component, "alias": alias, "core": core}
        if fix_final_verify:
            self._last_call["fix_final_verify"] = True
        if limits is not None:
            self._last_call["limits"] = _limits_record(limits)

    def save_result(self, result: AgentResult) -> None:
        """result.json を書き、合計に足す。

        同じ反復でやり直した呼び出し（save_retry の後）も額とトークンは足し、反復の数だけは増やさない。
        """
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        summary = {
            **self._last_call,
            "status": result.status,
            "terminal_reason": result.terminal_reason,
            "model": result.model,
            "session_id": result.session_id,
            "extra": dict(result.extra),
            "num_turns": result.num_turns,
            "usage": dict(result.usage),
            "cost_usd": result.cost_usd,
            "violations": list(result.violations),
            "error_kind": result.error_kind,
            "retry_at": result.retry_at,
            "answer": result.answer,
            "answer_error": result.answer_error,
        }
        _write_json(self.iteration_dir(self._iteration) / RESULT_FILE, summary)
        self._last_result = summary

        totals = self._meta["totals"]
        if self._counted != self._iteration:
            totals["iterations"] += 1
            self._counted = self._iteration
        for key, value in result.usage.items():
            totals["usage"][key] = totals["usage"].get(key, 0) + value
        if result.cost_usd is None:
            self._cost_known = False
        totals["cost_usd"] = (
            round((totals["cost_usd"] or 0) + result.cost_usd, 6) if self._cost_known else None
        )

    def start_waiting(self, reason: str, until: float) -> None:
        """やり直しを待つ前に呼ぶ。理由と再開の予定時刻（Unix 秒）を meta.json の waiting に入れる。"""
        self._meta["waiting"] = {
            "reason": reason,
            "until": _iso(datetime.fromtimestamp(until, timezone.utc)),
        }
        self._write_meta()

    def stop_waiting(self) -> None:
        """待ち終わったら呼ぶ。"""
        self._meta.pop("waiting", None)
        self._write_meta()

    def save_retry(self, reason: str, wait_seconds: float) -> None:
        """やり直す直前に呼ぶ。保存済みの失敗した結果を、理由と待った秒数を足して retries.jsonl へ移す。

        やり直した呼び出しが結果を返さずに終わったとき、前の結果がその回のものに見えないよう result.json は消す。
        """
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        directory = self.iteration_dir(self._iteration)
        line = {**self._last_result, "retry_reason": reason, "wait_seconds": round(wait_seconds)}
        with (directory / RETRIES_FILE).open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
        (directory / RESULT_FILE).unlink()

    def save_commit(self, commit: dict[str, Any] | None) -> None:
        """commit.json を書く（`--commit` のときだけ）。差分が無かった回は null。"""
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        _write_json(self.iteration_dir(self._iteration) / COMMIT_FILE, commit)

    def save_verify(self, verify: VerifyResult) -> None:
        """verify.json（要約）と verify.log（全出力）を書く（`--verify` のときだけ）。"""
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        directory = self.iteration_dir(self._iteration)
        _write_json(directory / VERIFY_FILE, verify.to_record())
        (directory / VERIFY_LOG_FILE).write_text(verify.log_text(), encoding="utf-8")

    def save_stop(self, reason: StopReason) -> None:
        """stop.json を書く（エージェントを呼ばずに止まった回だけ）。"""
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        _write_json(self.iteration_dir(self._iteration) / STOP_FILE, {"reason": reason})

    def context(self) -> RunContext:
        return RunContext(self.run_id, self._iteration)

    # --- イベント ---
    def wrap_on_event(
        self, on_event: Callable[[AgentEvent], None] | None
    ) -> Callable[[AgentEvent], None]:
        """events.jsonl に追記してから on_event（None なら表示なし）を呼ぶ関数を返す。"""
        path = self.run_dir / EVENTS_FILE

        def handle(event: AgentEvent) -> None:
            line = {
                "ts": _iso(_now()),
                "iteration": self._iteration,
                "kind": event.kind,
                "text": event.text,
            }
            if event.kind == "tool" and event.data.get("input"):
                line["input"] = event.data["input"]
            elif event.kind == "tool_result":
                line["output"] = event.data.get("output", "")
                line["is_error"] = bool(event.data.get("is_error"))
            elif event.kind in ("question", "answer"):  # 全文は asks/ にある
                line["ask"] = event.data["question"].number
                if event.kind == "answer":
                    line["outcome"] = event.data["answer"].outcome
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
            if on_event is not None:
                on_event(event)

        return handle


def _limits_record(limits: Any) -> dict[str, Any]:
    """コアの上限（dataclass か dict）を記録用の dict にする。None（省略した任意の上限）は落とす。"""
    if dataclasses.is_dataclass(limits) and not isinstance(limits, type):
        limits = dataclasses.asdict(limits)
    return {k: v for k, v in dict(limits).items() if v is not None}


# --- 読む側（runs.py）の小道具 ---
class RunNotFound(LookupError):
    """run_id（前方一致）に当たる実行ディレクトリが無い、または複数に当たった。"""


@dataclass(frozen=True)
class IterationRecord:
    """反復ディレクトリ 1 つの中身。無いファイルは None。"""

    number: int
    path: Path
    result: dict[str, Any] | None
    commit: dict[str, Any] | None
    verify: dict[str, Any] | None
    has_commit_file: bool  # commit.json があるか（中身が null = 差分なし、と区別する）
    stop: dict[str, Any] | None = None  # stop.json（prepare で止まった回）。古い記録には無い
    retries: tuple[dict[str, Any], ...] = ()  # retries.jsonl（やり直す前に失敗した呼び出し）


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    """壊れた行（書きかけなど）は飛ばす。"""
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def list_run_dirs(log_file: Path | None = None) -> list[Path]:
    """meta.json を持つ実行ディレクトリを新しい順に返す（run_id の名前順 = 時刻順）。"""
    return list_run_dirs_in(runs_dir(log_file))


def list_run_dirs_in(root: Path) -> list[Path]:
    """root（runs/）の下の、meta.json を持つ実行ディレクトリを新しい順に返す。"""
    if not root.is_dir():
        return []
    dirs = [d for d in root.iterdir() if (d / META_FILE).is_file()]
    return sorted(dirs, key=lambda d: d.name, reverse=True)


def resolve_run_dir(prefix: str, log_file: Path | None = None) -> Path:
    """run_id か、その前方一致（無ければ後方一致）で実行ディレクトリを 1 つに決める。0 件・複数件は RunNotFound。"""
    dirs = list_run_dirs(log_file)
    exact = [d for d in dirs if d.name == prefix]
    if exact:
        return exact[0]
    hits = [d for d in dirs if d.name.startswith(prefix)]
    if not hits:  # 末尾の 16 進（`-b56e`）だけでも引けるようにする
        hits = [d for d in dirs if d.name.endswith(prefix)]
    if not hits:
        msg = f"実行が見つかりません: {prefix}（場所: {runs_dir(log_file)}）"
        if dirs:  # 打ち間違いに気づけるよう、新しい順に 5 件まで出す
            msg += "\n候補（新しい順）:\n" + "\n".join(f"  {d.name}" for d in dirs[:5])
        raise RunNotFound(msg)
    if len(hits) > 1:
        names = "\n".join(f"  {d.name}" for d in hits)
        raise RunNotFound(f"前方一致が複数あります: {prefix}\n{names}")
    return hits[0]


def read_meta(run_dir: Path) -> dict[str, Any]:
    return _read_json(run_dir / META_FILE)


def read_iterations(run_dir: Path) -> list[IterationRecord]:
    """反復ディレクトリを番号順に読む。"""
    root = run_dir / ITERATIONS_DIR
    if not root.is_dir():
        return []
    records = []
    for d in sorted(root.iterdir()):
        if not (d.is_dir() and d.name.isdigit()):
            continue

        def opt(name: str, d: Path = d) -> Any:
            path = d / name
            return _read_json(path) if path.is_file() else None

        records.append(
            IterationRecord(
                number=int(d.name),
                path=d,
                result=opt(RESULT_FILE),
                commit=opt(COMMIT_FILE),
                verify=opt(VERIFY_FILE),
                has_commit_file=(d / COMMIT_FILE).is_file(),
                stop=opt(STOP_FILE),
                retries=tuple(_read_jsonl(d / RETRIES_FILE)),
            )
        )
    return sorted(records, key=lambda r: r.number)


def read_events(run_dir: Path, iteration: int | None = None) -> list[dict[str, Any]]:
    """events.jsonl の行。iteration を渡すとその反復の行だけ。"""
    rows = _read_jsonl(run_dir / EVENTS_FILE)
    if iteration is None:
        return rows
    return [row for row in rows if row.get("iteration") == iteration]


def agent_records(run_id: str, log_file: Path | None = None) -> list[dict[str, Any]]:
    """agent.jsonl から run_id の行を拾う（run_id の無い旧い行は当たらない）。"""
    return [
        row for row in _read_jsonl(log_file or default_log_file()) if row.get("run_id") == run_id
    ]


def find_commits(run_id: str, git_dir: str | Path | None) -> list[dict[str, str]]:
    """共通 Git ディレクトリから、run_id に結び付くコミットを探す。

    反復ごとのコミット（トレーラ `Run-Id: <id>`。ブランチが残っている間だけ）と、
    取り込んだコミット（本文の `Dogfood-Run: <id>`）。Git ディレクトリが無ければ空。
    """
    if git_dir is None or not Path(git_dir).is_dir():
        return []
    found: dict[str, dict[str, str]] = {}
    for kind, pattern in (("iteration", f"Run-Id: {run_id}"), ("merged", f"Dogfood-Run: {run_id}")):
        try:
            done = subprocess.run(
                [
                    "git",
                    "--git-dir",
                    str(git_dir),
                    "log",
                    "--all",
                    "--fixed-strings",
                    "--grep",
                    pattern,
                    "--format=%H%x09%s",
                ],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            continue
        if done.returncode != 0:
            continue
        for line in done.stdout.splitlines():
            sha, _, subject = line.partition("\t")
            found.setdefault(sha, {"hash": sha, "subject": subject, "kind": kind})
    return list(found.values())
