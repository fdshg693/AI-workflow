"""cline ブリッジの起動オーバーヘッドを計測する（plans/wrapper-cline-core/03-startup-measurement.md）。

A. 起動: `node bridge.mjs` の起動 → `ready` まで（API 不要）
B. 初回実行の上乗せ: 同じ短いプロンプトを、毎回新しいブリッジで送ったときと、
   同じブリッジで 2 回目以降に送ったときの所要時間の差
   - `--with-mock`: ローカルの OpenAI 互換モック（常に "OK" を返す）に向ける。API 不要で、
     ブリッジ内の初回コスト（プロバイダの遅延 import・クライアント生成など）だけを測る
   - `--with-api`: config.toml の cline エイリアスで実 API に向ける（課金あり）。TLS の接続確立なども入る

アンブレラのルートで:
    uv run python -m agentflow.cores.cline.bench_startup
    uv run python -m agentflow.cores.cline.bench_startup --with-mock
    uv run python -m agentflow.cores.cline.bench_startup --with-api --config <config.toml> --alias <cline のエイリアス>

「初回」は計測の 1 回目（OS のディスクキャッシュが残っていれば warm）。本当の cold は
`sudo purge` の直後に実行して測る。
"""

from __future__ import annotations

import argparse
import json
import statistics
import threading
import time
import tomllib
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import anyio

from agentflow.cores.cline.bridge_client import BridgeClient, bridge_argv

READY_SECONDS = 60
RUN_SECONDS = 120
PROMPT = "OK とだけ返してください。ツールは使わないでください。"


def ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


def summary(label: str, values: list[float]) -> str:
    ordered = sorted(values)
    p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return f"{label}: n={len(values)} p50={statistics.median(values):.0f} ms p95={p95:.0f} ms min={ordered[0]:.0f} max={ordered[-1]:.0f}"


async def launch(argv: list[str]) -> tuple[BridgeClient, float, dict[str, Any]]:
    started = time.perf_counter()
    bridge = await BridgeClient.launch(argv)
    ready = await bridge.wait_ready(READY_SECONDS)
    return bridge, ms(time.perf_counter() - started), ready


async def measure_startup(argv: list[str], count: int) -> None:
    walls: list[float] = []
    internal: list[float] = []
    for i in range(count + 1):
        bridge, wall, ready = await launch(argv)
        await bridge.aclose()
        if i == 0:
            print(
                f"A 初回: 起動→ready {wall:.0f} ms（ブリッジ内 startupMs={ready.get('startupMs')}）"
                f" sdk={ready.get('sdkVersion')}"
            )
            continue
        walls.append(wall)
        internal.append(float(ready.get("startupMs") or 0))
    print(summary("A 起動→ready（親から見た壁時計）", walls))
    print(summary("A ブリッジ内 startupMs（Node 起動〜SDK import）", internal))


def base_message(
    provider_id: str, model_id: str, api_key: str, base_url: str | None
) -> dict[str, Any]:
    return {
        "type": "run",
        "prompt": PROMPT,
        "systemPrompt": None,
        "workdir": str(Path(__file__).resolve().parent),
        "access": "read-only",
        "providerId": provider_id,
        "modelId": model_id,
        "apiKey": api_key,
        "baseUrl": base_url,
        "limits": {"maxIterations": 1, "maxTotalTokens": 20000, "maxCostUsd": None},
        "protectedPaths": [],
    }


class MockHandler(BaseHTTPRequestHandler):
    """OpenAI 互換の chat/completions。ストリームで "OK" を 1 つ返して終わる。"""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:
        pass

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("content-length", 0)))
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("connection", "close")
        self.end_headers()
        base = {"id": "mock", "object": "chat.completion.chunk", "created": 0, "model": "mock"}
        chunks = [
            {
                **base,
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": "OK"},
                        "finish_reason": None,
                    }
                ],
            },
            {
                **base,
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11},
            },
        ]
        for chunk in chunks:
            self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def start_mock() -> tuple[ThreadingHTTPServer, dict[str, Any]]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/v1"
    return server, base_message("openai-compatible", "mock", "mock", url)


def api_message(config_path: Path, alias: str) -> dict[str, Any]:
    """config.toml のうち、このエイリアスとそのプロバイダだけを読む（ワークフローの表は見ない）。"""
    from agentflow.common.env import load_dotenv
    from agentflow.common.validate import Checker
    from agentflow.cores.cline.core import CORE

    load_dotenv()
    load_dotenv(config_path.parent / ".env")
    data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    model = data["models"].get(alias)
    if not isinstance(model, dict) or model["core"] != "cline":
        raise SystemExit(f"cline のエイリアスではありません: {alias!r}")
    key = f"providers.{model['provider']}"
    provider = CORE.parse_provider(data["providers"][model["provider"]], Checker(config_path), key)
    return base_message(provider.provider_id, model["id"], provider.api_key(), provider.base_url)


async def run_once(bridge: BridgeClient, base: dict[str, Any]) -> tuple[float, str]:
    run_id = uuid.uuid4().hex
    started = time.perf_counter()
    await bridge.send({**base, "id": run_id})
    with anyio.fail_after(RUN_SECONDS):
        while (message := await bridge.receive()) is not None:
            if message.get("id") == run_id and message.get("type") in ("result", "error"):
                return ms(time.perf_counter() - started), str(
                    message.get("reason") or message.get("message")
                )
    raise RuntimeError("ブリッジが result を返さずに終了しました")


async def measure_first_run(argv: list[str], base: dict[str, Any], count: int, label: str) -> None:
    print(f"B（{label}）")
    fresh: list[float] = []
    fresh_total: list[float] = []
    for _ in range(count):
        bridge, wall, _ready = await launch(argv)
        try:
            took, reason = await run_once(bridge, base)
        finally:
            await bridge.aclose()
        fresh.append(took)
        fresh_total.append(wall + took)
        print(f"  新しいブリッジ: {took:.0f} ms（起動込み {wall + took:.0f} ms） reason={reason}")

    reused: list[float] = []
    bridge, _wall, _ready = await launch(argv)
    try:
        await run_once(bridge, base)  # 1 回目は捨てる（ここで初回の上乗せが出る）
        for _ in range(count):
            took, reason = await run_once(bridge, base)
            reused.append(took)
            print(f"  同じブリッジの 2 回目以降: {took:.0f} ms reason={reason}")
    finally:
        await bridge.aclose()

    print(summary("B 新しいブリッジでの実行", fresh))
    print(summary("B 新しいブリッジでの実行（起動込み）", fresh_total))
    print(summary("B 同じブリッジの 2 回目以降", reused))
    diff = statistics.median(fresh) - statistics.median(reused)
    print(f"B 初回実行の上乗せ（p50 の差）: {diff:.0f} ms")


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--count", type=int, default=20, help="A の回数（既定 20。初回は別に表示）")
    parser.add_argument("--node", default="node", help="Node のパス（既定 node）")
    parser.add_argument(
        "--with-mock", action="store_true", help="B をローカルのモックで測る（API 不要）"
    )
    parser.add_argument("--with-api", action="store_true", help="B も測る（実 API・課金あり）")
    parser.add_argument(
        "--config", type=Path, help="--with-api で読む config.toml（隣の .env も読む）"
    )
    parser.add_argument("--alias", help="B で使う cline のエイリアス（config.toml）")
    parser.add_argument(
        "--api-count", type=int, default=5, help="--with-api の B の各条件の回数（既定 5）"
    )
    args = parser.parse_args()

    argv = bridge_argv(args.node)
    if args.with_api and not (args.alias and args.config):
        parser.error("--with-api には --config と --alias が必要です")
    await measure_startup(argv, args.count)
    if args.with_mock:
        server, base = start_mock()
        try:
            await measure_first_run(argv, base, args.count, "モック")
        finally:
            server.shutdown()
    if args.with_api:
        await measure_first_run(
            argv, api_message(args.config, args.alias), args.api_count, f"実 API: {args.alias}"
        )


if __name__ == "__main__":
    anyio.run(main)
