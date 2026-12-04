"""Node ブリッジ（bridge/bridge.mjs）の子プロセスを起動し、JSON Lines でやり取りする。

プロトコルは cores/cline/AGENTS.md を参照。今は単発起動（run() ごとに起動・終了）だけ。
起動の上乗せは約 0.3 秒と小さいので常駐モードは作っていない（agentflow/AGENTS.md の cores/cline）。
プロトコルは id 付きなので、常駐に切り替えるときもこのクラスをそのまま使える。
"""

from __future__ import annotations

import json
import shutil
from contextlib import suppress
from pathlib import Path
from typing import Any

import anyio
from anyio.abc import Process
from anyio.streams.buffered import BufferedByteReceiveStream

BRIDGE_DIR = Path(__file__).resolve().parent / "bridge"
BRIDGE_SCRIPT = BRIDGE_DIR / "bridge.mjs"
SDK_MARKER = BRIDGE_DIR / "node_modules" / "@cline" / "agents" / "package.json"
INSTALL_HINT = "アンブレラのルートで `pnpm install` を実行してください（workflow/agentflow/src/agentflow/cores/cline/bridge の依存）"
MAX_LINE_BYTES = 64 * 1024 * 1024  # 長い出力テキストも 1 行で届く
CLOSE_SECONDS = 5


class BridgeError(RuntimeError):
    """ブリッジが起動しない・プロトコルが壊れた。"""


def bridge_argv(node: str) -> list[str]:
    """ブリッジの起動コマンド。node か bridge の依存が無ければ、直し方を添えた RuntimeError。"""
    if not SDK_MARKER.is_file():
        raise RuntimeError(f"cline ブリッジの依存がありません。{INSTALL_HINT}")
    resolved = shutil.which(node)  # Windows では node.exe も探す
    if resolved is None:
        raise RuntimeError(
            f"Node.js が見つかりません: {node!r}（Node 22 以上を入れるか、[cores.cline] node にパスを書いてください）"
        )
    return [resolved, str(BRIDGE_SCRIPT)]


class BridgeClient:
    """1 つのブリッジ子プロセス。`launch()` で起動し、使い終わったら必ず `aclose()` する。"""

    def __init__(self, process: Process):
        self.process = process
        self._stdout = BufferedByteReceiveStream(process.stdout)  # type: ignore[arg-type]
        self.ready: dict[str, Any] | None = None

    @classmethod
    async def launch(cls, argv: list[str]) -> BridgeClient:
        # stderr は親に流す（ブリッジのデバッグ出力・SDK の警告）
        process = await anyio.open_process(argv, cwd=BRIDGE_DIR, stderr=None)
        return cls(process)

    async def wait_ready(self, timeout: float) -> dict[str, Any]:
        with anyio.fail_after(timeout):
            message = await self.receive()
        if message is None:
            raise BridgeError(
                f"ブリッジが起動直後に終了しました（終了コード {self.process.returncode}）"
            )
        if message.get("type") != "ready":
            raise BridgeError(f"ブリッジの最初の応答が ready ではありません: {message!r}")
        self.ready = message
        return message

    async def send(self, message: dict[str, Any]) -> None:
        assert self.process.stdin is not None
        line = json.dumps(message, ensure_ascii=False) + "\n"
        await self.process.stdin.send(line.encode("utf-8"))

    async def receive(self) -> dict[str, Any] | None:
        """次のメッセージ。stdout が閉じたら None。"""
        try:
            raw = await self._stdout.receive_until(b"\n", MAX_LINE_BYTES)
        except (anyio.EndOfStream, anyio.IncompleteRead, anyio.ClosedResourceError):
            return None
        line = raw.decode("utf-8").strip()  # Windows の CRLF も落とす
        if not line:
            return await self.receive()
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            raise BridgeError(f"ブリッジの出力が JSON ではありません: {line[:200]!r}") from exc
        if not isinstance(message, dict):
            raise BridgeError(f"ブリッジの出力がオブジェクトではありません: {line[:200]!r}")
        return message

    async def aclose(self, grace: float | None = None) -> None:
        """stdin を閉じて自発的な終了を待ち、終わらなければ kill する。キャンセルされても最後まで行う。"""
        grace = CLOSE_SECONDS if grace is None else grace
        with anyio.CancelScope(shield=True):
            if self.process.stdin is not None:
                with suppress(Exception):
                    await self.process.stdin.aclose()
            with anyio.move_on_after(grace):
                await self.process.wait()
            if self.process.returncode is None:
                with suppress(ProcessLookupError):
                    self.process.kill()
                with anyio.move_on_after(grace):
                    await self.process.wait()
            with suppress(Exception):
                await self.process.aclose()
