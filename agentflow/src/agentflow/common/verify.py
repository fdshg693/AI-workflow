"""反復ごとの検証（`--verify`）。

各反復のエージェント実行の後で、アプリが workdir を cwd にして検証コマンドを順に実行する。
コマンドは `shlex.split` で分け、シェルを通さない（環境変数は `env KEY=VALUE cmd` の形で渡す）。
最初に失敗したコマンドで止める。結果は実行ディレクトリ（verify.json / verify.log）とコミットのトレーラに残し、
失敗の出力の末尾は次の反復のプロンプトに足す（common/loop.py）。
検証コマンドがあることは、システムプロンプトの末尾で伝える（verify_guidance）。

検証コマンドはエージェントが書き換えたコード（conftest.py など）をユーザーの権限で実行する。
使い捨ての worktree・自分のリポジトリの範囲で使う。
"""

from __future__ import annotations

import os
import shlex
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

VERIFY_TIMEOUT_SECONDS = 600
KILL_WAIT_SECONDS = 10  # 止めた後、終了と残りの出力を待つ上限
TAIL_LINES = 60
TAIL_CHARS = 4000


@dataclass(frozen=True)
class CommandResult:
    """検証コマンド 1 つの結果。exit_code は起動できなかった・タイムアウトなら None。"""

    command: str
    exit_code: int | None
    duration_s: float
    output: str  # stdout と stderr をまとめたもの
    timed_out: bool = False
    error: str | None = None  # 起動できなかった理由

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def status_text(self) -> str:
        if self.timed_out:
            return "タイムアウト"
        if self.error is not None:
            return f"起動できません: {self.error}"
        return f"終了コード {self.exit_code}"


@dataclass(frozen=True)
class VerifyResult:
    """1 反復分の検証。commands は実行した分だけ（最初の失敗で止める）。"""

    commands: tuple[CommandResult, ...]
    timeout_s: int

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.commands)

    @property
    def failed(self) -> CommandResult | None:
        return next((c for c in self.commands if not c.ok), None)

    @property
    def tail(self) -> str:
        """失敗したコマンドの出力の末尾（成功なら最後のコマンドの末尾）。"""
        target = self.failed or (self.commands[-1] if self.commands else None)
        return tail_text(target.output) if target is not None else ""

    @property
    def duration_s(self) -> float:
        return round(sum(c.duration_s for c in self.commands), 3)

    def trailer(self) -> str:
        """コミットのトレーラ `Verify:` の値。"""
        if self.ok:
            return f"pass ({len(self.commands)})"
        index = self.commands.index(self.failed)  # type: ignore[arg-type]
        return f"fail ({index + 1}/{len(self.commands)}: {self.failed.status_text()})"  # type: ignore[union-attr]

    def summary(self) -> str:
        """標準出力の 1 行。"""
        if self.ok:
            return f"検証: pass（{len(self.commands)} コマンド、{self.duration_s:.1f} 秒）"
        failed = self.failed
        assert failed is not None
        return f"検証: fail（{failed.command} — {failed.status_text()}）"

    def to_record(self) -> dict[str, Any]:
        """verify.json の中身。runs.py は ok と tail を読む。"""
        return {
            "ok": self.ok,
            "timeout_s": self.timeout_s,
            "duration_s": self.duration_s,
            "commands": [
                {
                    "command": c.command,
                    "exit_code": c.exit_code,
                    "duration_s": c.duration_s,
                    "timed_out": c.timed_out,
                    "error": c.error,
                }
                for c in self.commands
            ],
            "tail": self.tail,
        }

    def log_text(self) -> str:
        """verify.log の中身（全出力）。"""
        parts = []
        for c in self.commands:
            parts.append(f"$ {c.command}\n")
            parts.append(c.output if c.output.endswith("\n") or not c.output else c.output + "\n")
            parts.append(f"# {c.status_text()}（{c.duration_s:.1f} 秒）\n\n")
        return "".join(parts)


def tail_text(text: str, lines: int = TAIL_LINES, chars: int = TAIL_CHARS) -> str:
    """末尾 lines 行、さらに末尾 chars 文字まで。"""
    kept = "\n".join(text.rstrip("\n").splitlines()[-lines:])
    return kept if len(kept) <= chars else kept[-chars:]


def parse_command(command: str) -> list[str]:
    """`shlex.split` で分ける。空・引用符の閉じ忘れは ValueError。"""
    argv = shlex.split(command)
    if not argv:
        raise ValueError("空のコマンドです")
    return argv


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    """子孫ごと止める。Windows にはプロセスグループへの kill が無いので taskkill で木をたどる。"""
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=KILL_WAIT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        process.kill()  # taskkill が失敗しても直接の子は止める（終了済みなら何もしない）
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        process.kill()


def run_command(command: str, workdir: Path, timeout: int) -> CommandResult:
    """1 コマンドを実行する。タイムアウトしたらプロセスグループごと止める（uv → pytest の孫も）。"""
    started = time.monotonic()

    def elapsed() -> float:
        return round(time.monotonic() - started, 3)

    try:
        argv = parse_command(command)
        process = subprocess.Popen(
            argv,
            cwd=workdir,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except (OSError, ValueError) as exc:
        return CommandResult(command, None, elapsed(), "", error=str(exc))
    try:
        out, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(process)
        try:
            out, _ = process.communicate(timeout=KILL_WAIT_SECONDS)
        except subprocess.TimeoutExpired as exc:
            # 親が先に終わった孫は Windows ではたどれず、出力のパイプを握り続けることがある
            out = exc.output
        return CommandResult(command, None, elapsed(), _decode(out), timed_out=True)
    except BaseException:  # Ctrl+C などで抜けるときも子を残さない
        _kill_group(process)
        process.wait()
        raise
    return CommandResult(command, process.returncode, elapsed(), _decode(out))


def _decode(data: bytes | None) -> str:
    return (data or b"").decode("utf-8", errors="replace")


def run_verify(
    commands: Sequence[str], workdir: Path, timeout: int = VERIFY_TIMEOUT_SECONDS
) -> VerifyResult:
    """commands を順に実行し、最初に失敗したところで止める。timeout はコマンドごとの秒数。"""
    results: list[CommandResult] = []
    for command in commands:
        result = run_command(command, workdir, timeout)
        results.append(result)
        if not result.ok:
            break
    return VerifyResult(tuple(results), timeout)


def verify_guidance(commands: Sequence[str]) -> str:
    """システムプロンプトの末尾に足す節。commands が空なら空文字（プロンプトを変えない）。

    エージェントはシェルを使えないので、テストの実行・確認だけのタスクを作らないよう伝える。
    検証の成功は次の反復に伝えないので、ここでも触れない。
    """
    if not commands:
        return ""
    lines = [
        "",
        "## 検証（アプリが実行する）",
        "",
        "あなたはコマンドを実行できない代わりに、各実行の後でアプリが作業ディレクトリで",
        "次の検証コマンドを順に実行する:",
        *(f"- `{command}`" for command in commands),
        "失敗したら、出力の末尾を次の実行のプロンプトに「前回の検証結果（失敗）」として渡す。",
        "テストの実行や「テストが通ることを確認する」だけのタスクは作らない（検証はアプリがやる）。",
    ]
    return "\n".join(lines) + "\n"


def failure_prompt(result: VerifyResult) -> str | None:
    """次の反復のプロンプトの末尾に足す文。成功なら None。"""
    failed = result.failed
    if failed is None:
        return None
    return "\n".join(
        [
            "前回の検証結果（失敗）:",
            "前回の実行の後で、アプリが次の検証コマンドを実行して失敗しました。"
            "原因が作業ディレクトリ内のファイルにあるなら、今回の作業で直してください。",
            f"コマンド: {failed.command}（{failed.status_text()}）",
            "出力の末尾:",
            "---",
            result.tail,
            "---",
        ]
    )
