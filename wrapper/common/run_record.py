"""反復ワークフローの起動単位の記録（実行 ID・実行ディレクトリ）。

起動ごとに run_id を振り、`<log_file の親>/runs/<run_id>/` に次を残す。

- meta.json: 起動条件（目標・argv・workdir・設定のハッシュ・Git の位置・上限）と終わり方（exit_code・stop_reason・合計）
- events.jsonl: エージェントの進捗イベント（1 行 1 件。ts / iteration / kind / text）
- iterations/NN/: before/（prepare の前の state）・agent/（エージェント直後）・after/（after_run の後）の写しと、
  prompt.md・system_prompt.md・result.json

agent.jsonl の各行には run_id / iteration が入り（RunContext）、この記録と結び付く。
"""

from __future__ import annotations

import hashlib
import json
import secrets
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from common.interface import AgentEvent, AgentResult
from common.paths import LOG_FILE

StopReason = Literal[
    "all_done",
    "prepare_stopped",
    "agent_failed",
    "stagnant",
    "max_iterations",
    "cancelled",
    "error",
]
Snapshot = Literal["before", "agent", "after"]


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
    return (log_file or LOG_FILE).parent / "runs"


def git_info(workdir: Path) -> dict[str, str | None] | None:
    """workdir が Git 管理下なら HEAD・ブランチ・共通 Git ディレクトリを返す。管理外なら None。"""

    def git(*args: str) -> str | None:
        try:
            done = subprocess.run(
                ["git", "-C", str(workdir), *args],
                capture_output=True,
                text=True,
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


def _sha256(path: Path | None) -> str | None:
    if path is None or not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n", "utf-8")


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
    ):
        self.workflow = workflow
        self.run_id = run_id or new_run_id(workflow)
        self.run_dir = runs_dir(log_file) / self.run_id
        self.workdir = workdir
        self.state_files = tuple(state_files)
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
            "git": None,
            "state_files": list(self.state_files),
            "limits": {},
            "components": {},
            "started_at": None,
            "finished_at": None,
            "exit_code": None,
            "stop_reason": None,
            "error": None,
            "totals": {"iterations": 0, "cost_usd": None, "usage": {}},
        }
        self._iteration: int | None = None
        self._last_call: dict[str, str] = {}
        self._cost_known = True

    # --- 起動と終了 ---
    def start(self, **limits: int) -> None:
        """実行ディレクトリと meta.json（開始時点）を作り、run_id を表示する。"""
        self.run_dir.mkdir(parents=True, exist_ok=False)
        self._meta.update(started_at=_iso(_now()), limits=limits, git=git_info(self.workdir))
        self._write_meta()
        print(f"実行 ID: {self.run_id}（記録: {self.run_dir}）", flush=True)

    def finish(
        self, exit_code: int | None, stop_reason: StopReason, error: str | None = None
    ) -> None:
        self._meta.update(
            finished_at=_iso(_now()), exit_code=exit_code, stop_reason=stop_reason, error=error
        )
        self._write_meta()
        print(
            f"実行 ID: {self.run_id} 終了（exit_code={exit_code} stop_reason={stop_reason}）",
            flush=True,
        )

    @property
    def meta(self) -> dict[str, Any]:
        return self._meta

    def _write_meta(self) -> None:
        _write_json(self.run_dir / "meta.json", self._meta)

    # --- 反復 ---
    def iteration_dir(self, iteration: int) -> Path:
        return self.run_dir / "iterations" / f"{iteration:02d}"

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
        self, *, prompt: str, system_prompt: str | None, component: str, alias: str, core: str
    ) -> None:
        """実際に渡したプロンプトを書き、使ったコンポーネントを meta に足す。"""
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        directory = self.iteration_dir(self._iteration)
        (directory / "prompt.md").write_text(prompt, encoding="utf-8")
        if system_prompt is not None:
            (directory / "system_prompt.md").write_text(system_prompt, encoding="utf-8")
        self._meta["components"].setdefault(component, {"alias": alias, "core": core})
        self._last_call = {"component": component, "alias": alias, "core": core}

    def save_result(self, result: AgentResult) -> None:
        """result.json を書き、合計に足す。"""
        assert self._iteration is not None, "begin_iteration の前には呼べません"
        summary = {
            **self._last_call,
            "status": result.status,
            "terminal_reason": result.terminal_reason,
            "model": result.model,
            "session_id": result.session_id,
            "num_turns": result.num_turns,
            "usage": dict(result.usage),
            "cost_usd": result.cost_usd,
            "violations": list(result.violations),
        }
        _write_json(self.iteration_dir(self._iteration) / "result.json", summary)

        totals = self._meta["totals"]
        totals["iterations"] += 1
        for key, value in result.usage.items():
            totals["usage"][key] = totals["usage"].get(key, 0) + value
        if result.cost_usd is None:
            self._cost_known = False
        totals["cost_usd"] = (
            round((totals["cost_usd"] or 0) + result.cost_usd, 6) if self._cost_known else None
        )

    def context(self) -> RunContext:
        return RunContext(self.run_id, self._iteration)

    # --- イベント ---
    def wrap_on_event(
        self, on_event: Callable[[AgentEvent], None] | None
    ) -> Callable[[AgentEvent], None]:
        """events.jsonl に追記してから on_event（None なら表示なし）を呼ぶ関数を返す。"""
        path = self.run_dir / "events.jsonl"

        def handle(event: AgentEvent) -> None:
            line = {
                "ts": _iso(_now()),
                "iteration": self._iteration,
                "kind": event.kind,
                "text": event.text,
            }
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
            if on_event is not None:
                on_event(event)

        return handle
