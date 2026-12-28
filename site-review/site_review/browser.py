"""``playwright-cli`` をプログラムから動かす。

URL はコマンドの引数に渡さない。Windows の ``playwright-cli`` は ``.CMD`` で、``&`` を含む引数は
途中で切れ、続きがコマンドとして実行される。スクリプトに JSON として書き、``run-code --filename`` で渡す。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import IO, Any

JS = Path(__file__).parent / "js"
DESKTOP = {"width": 1280, "height": 800}
MOBILE = {"width": 390, "height": 844}
MAX_HEIGHT = 12000  # これより長いページは、全体の画像を途中で切る
COMMAND_TIMEOUT = 180


class BrowserError(RuntimeError):
    """playwright-cli が失敗した。"""


def _kill_tree(process: subprocess.Popen) -> None:
    # .CMD の先の node まで止めないと、裏で動き続ける
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)


def _text(file: IO[bytes]) -> str:
    file.seek(0)
    return file.read().decode("utf-8", errors="replace")


def script(name: str, args: dict) -> str:
    source = (JS / f"{name}.js").read_text(encoding="utf-8")
    # U+2028/2029 は JSON では文字のまま、JS では改行になりうるので、ASCII に逃がす
    return source.replace("__ARGS__", json.dumps(args, ensure_ascii=True))


class Browser:
    """1 つの名前付きセッション。``cwd`` の下の ``.playwright-cli/`` に CLI の記録が残る。"""

    def __init__(self, session: str, cwd: Path, profile: Path | None = None):
        command = shutil.which("playwright-cli")
        if not command:
            raise BrowserError(
                "playwright-cli が見つかりません。`npm install -g @playwright/cli@latest` か"
                " `pnpm add -g @playwright/cli` で入れてください"
            )
        if profile and sys.platform == "win32" and re.search(r'[&|<>^%"!]', str(profile)):
            raise BrowserError(f"プロファイルのパスに使えない文字があります: {profile}")
        self.command = command
        self.session = session
        self.cwd = cwd
        self.profile = profile

    def _run(self, *args: str, timeout: float = COMMAND_TIMEOUT) -> dict:
        # パイプでなくファイルで受ける。`open` で残るブラウザの常駐プロセスが出力先を引き継ぐことがあり
        # （Windows で mise の shim の node を使うとき）、パイプだと閉じるのを待ち続ける
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            process = subprocess.Popen(
                [self.command, f"-s={self.session}", *args, "--json"],
                cwd=self.cwd,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=sys.platform != "win32",
            )
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                _kill_tree(process)
                process.wait()
                raise BrowserError(f"playwright-cli が {timeout:.0f} 秒で終わりません: {args[0]}")
            out, err = (_text(file) for file in (stdout, stderr))
        # 失敗しても終了コード 0 の版があるので、出力で判定する
        try:
            data = json.loads(out)
        except ValueError:
            raise BrowserError((out + err).strip()[:1000] or "出力がありません") from None
        if data.get("isError") or process.returncode:
            raise BrowserError(str(data.get("error") or out).strip()[:1000])
        return data

    def open(self, headed: bool = False) -> None:
        self.cwd.mkdir(parents=True, exist_ok=True)
        args = ["open", "about:blank"]
        if self.profile:
            self.profile.mkdir(parents=True, exist_ok=True)
            args.append(f"--profile={self.profile}")
        if headed:
            args.append("--headed")
        self.close()  # 前回の異常終了で残ったもの
        try:
            self._run(*args)
        except BrowserError as exc:
            if "already in use" in str(exc):
                raise BrowserError(
                    f"プロファイルが使用中です: {self.profile}\n"
                    "このプロファイルを開いているブラウザを閉じてから、やり直してください"
                ) from exc
            raise

    def close(self) -> None:
        with contextlib.suppress(BrowserError):
            self._run("close", timeout=30)

    def is_open(self) -> bool:
        data = self._run("list", timeout=30)
        return any(
            b["name"] == self.session and b["status"] == "open" for b in data.get("browsers", [])
        )

    def run(self, name: str, **args: Any) -> dict:
        path = self.cwd / ".playwright-cli" / "site-review.js"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(script(name, args), encoding="utf-8")
        data = self._run("run-code", "--filename=.playwright-cli/site-review.js")
        try:
            return json.loads(data["result"])
        except (KeyError, TypeError, ValueError) as exc:
            raise BrowserError(f"{name}.js の結果を読めません: {str(data)[:500]}") from exc

    def prepare(self) -> None:
        """巡回の前に 1 回。残っているキャッシュを消し、ダイアログが出ないようにする。"""
        self.run("init")

    def visit(self, url: str, settle: float) -> dict:
        return self.run(
            "visit",
            url=url,
            desktop=DESKTOP,
            timeout=30000,
            settle=int(settle * 1000),
            maxWait=15000,
        )

    def shoot(self, directory: Path) -> dict:
        directory.mkdir(parents=True, exist_ok=True)
        return self.run(
            "shoot",
            dir=directory.resolve().as_posix(),
            views={"desktop": DESKTOP, "mobile": MOBILE},
            maxHeight=MAX_HEIGHT,
        )

    def http(self, url: str) -> dict:
        return self.run("http", url=url, timeout=20000)

    def check(self, links: list[str], interval: float) -> dict[str, dict]:
        """中身を読まずに HTTP の状態だけを見る。"""
        return self.run("check", urls=links, interval=int(interval * 1000))

    def goto(self, url: str) -> None:
        self.run("goto", url=url, timeout=30000)
