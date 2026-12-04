// wrapper の cline コアが子プロセスとして起動するブリッジ。stdin/stdout の JSON Lines でやり取りする。
// プロトコルは ../AGENTS.md を参照。stdout はプロトコル専用で、ほかの出力はすべて stderr に向ける。

import { createInterface } from "node:readline"
import { performance } from "node:perf_hooks"
import { readFileSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath, pathToFileURL } from "node:url"

// SDK や依存が console に書いてもプロトコルを壊さないよう、先に stderr へ向ける
for (const name of ["log", "info", "debug", "warn"]) console[name] = (...args) => console.error(...args)

const SHUTDOWN_GRACE_MS = 5000

const writeLine = (message) => process.stdout.write(JSON.stringify(message) + "\n")

export async function main({ input = process.stdin, send = writeLine, loadSdk = defaultLoadSdk, exit = process.exit } = {}) {
  const { Agent, version } = await loadSdk()
  const { makeTools } = await import("./lib/tools.mjs")
  const { startRun } = await import("./lib/runner.mjs")
  send({ type: "ready", sdkVersion: version, startupMs: Math.round(performance.now()), pid: process.pid })

  /** @type {Map<string, { abort: (reason?: string) => void, promise: Promise<void> }>} */
  const runs = new Map()

  function handleRun(message) {
    const { id } = message
    if (runs.has(id)) return send({ type: "error", id, message: `run id already in use: ${id}` })
    let handle
    try {
      for (const key of ["prompt", "workdir", "providerId", "modelId"]) {
        if (typeof message[key] !== "string" || !message[key]) throw new Error(`run.${key} is required`)
      }
      const { tools } = makeTools({
        workdir: message.workdir,
        protectedPaths: message.protectedPaths ?? [],
        allowWrite: message.access === "workspace-write",
      })
      handle = startRun(message, {
        tools,
        AgentClass: Agent,
        onEvent: (event) => send({ type: "event", id, ...event }),
      })
    } catch (error) {
      return send({ type: "error", id, message: error?.message ?? String(error) })
    }
    const promise = handle.promise
      .then((result) => send({ type: "result", id, ...result }))
      .catch((error) => send({ type: "error", id, message: error?.message ?? String(error) }))
      .finally(() => runs.delete(id))
    runs.set(id, { abort: handle.abort, promise })
  }

  async function shutdown(code = 0) {
    for (const run of runs.values()) run.abort("aborted")
    const pending = Promise.allSettled([...runs.values()].map((r) => r.promise))
    await Promise.race([pending, new Promise((r) => setTimeout(r, SHUTDOWN_GRACE_MS).unref())])
    exit(code)
  }

  const lines = createInterface({ input, crlfDelay: Infinity })
  for await (const line of lines) {
    if (!line.trim()) continue
    let message
    try {
      message = JSON.parse(line)
    } catch (error) {
      send({ type: "error", id: null, message: `invalid JSON: ${error.message}` })
      continue
    }
    const id = message?.id ?? null
    switch (message?.type) {
      case "run":
        if (typeof id !== "string" || !id) send({ type: "error", id, message: "run.id is required" })
        else handleRun(message)
        break
      case "abort":
        runs.get(id)?.abort("aborted")
        break
      case "shutdown":
        return shutdown(0)
      default:
        send({ type: "error", id, message: `unknown message type: ${JSON.stringify(message?.type)}` })
    }
  }
  // stdin が閉じた（親が終わった）
  return shutdown(0)
}

async function defaultLoadSdk() {
  const { Agent } = await import("@cline/agents")
  let version = null
  try {
    // package.json は exports に無いので、入口（dist/index.js）の 1 つ上から読む
    const entry = fileURLToPath(import.meta.resolve("@cline/agents"))
    version = JSON.parse(readFileSync(join(dirname(entry), "..", "package.json"), "utf-8")).version
  } catch {
    // バージョンが取れなくても動作には関係ない
  }
  return { Agent, version }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error?.stack ?? String(error))
    process.exit(1)
  })
}
