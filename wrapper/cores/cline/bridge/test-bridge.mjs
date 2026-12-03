// bridge.mjs のプロトコルのテスト。前半は main() に偽の SDK と入出力を渡し、最後は実際に子プロセスで起動する。
import assert from "node:assert/strict"
import { spawn } from "node:child_process"
import { mkdtempSync, realpathSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { PassThrough } from "node:stream"
import { test } from "node:test"
import { main } from "./bridge.mjs"

class FakeAgent {
  static instances = []
  constructor(options) {
    this.options = options
    FakeAgent.instances.push(this)
  }
  subscribe(fn) {
    this.emit = fn
    return () => {}
  }
  run() {
    return new Promise((resolve) => {
      this.finish = resolve
      queueMicrotask(() => {
        this.emit({ type: "run-started" })
        this.emit({ type: "tool-started", toolCall: { toolName: "read_file" } })
        if (this.options.modelId === "quick") resolve({ status: "completed", outputText: "done", usage: { inputTokens: 1, outputTokens: 2 }, iterations: 1, agentId: "a", runId: "r" })
      })
    })
  }
  abort(reason) {
    this.finish({ status: "aborted", outputText: "", usage: {}, iterations: 1 })
  }
}

function harness() {
  const input = new PassThrough()
  const sent = []
  const waiters = []
  const send = (m) => {
    sent.push(m)
    for (const w of [...waiters]) if (w.match(m)) { waiters.splice(waiters.indexOf(w), 1); w.resolve(m) }
  }
  const waitFor = (match) => {
    const found = sent.find(match)
    return found ? Promise.resolve(found) : new Promise((resolve) => waiters.push({ match, resolve }))
  }
  let exitCode
  const done = main({ input, send, loadSdk: async () => ({ Agent: FakeAgent, version: "test" }), exit: (c) => { exitCode = c } })
  const write = (m) => input.write((typeof m === "string" ? m : JSON.stringify(m)) + "\n")
  return { input, sent, waitFor, write, done, exitCode: () => exitCode }
}

const workdir = () => realpathSync(mkdtempSync(join(tmpdir(), "cline-bridge-")))
const run = (id, extra = {}) => ({ type: "run", id, prompt: "p", workdir: workdir(), providerId: "cline-pass", modelId: "quick", access: "read-only", limits: { maxIterations: 3, maxTotalTokens: 100 }, ...extra })

test("ready → run → event → result、shutdown で終わる", async () => {
  const h = harness()
  const ready = await h.waitFor((m) => m.type === "ready")
  assert.equal(ready.sdkVersion, "test")
  assert.equal(typeof ready.startupMs, "number")
  h.write(run("1"))
  assert.deepEqual(await h.waitFor((m) => m.type === "event"), { type: "event", id: "1", kind: "tool", text: "read_file" })
  const result = await h.waitFor((m) => m.type === "result")
  assert.equal(result.id, "1")
  assert.equal(result.reason, "completed")
  assert.equal(result.text, "done")
  h.write({ type: "shutdown" })
  await h.done
  assert.equal(h.exitCode(), 0)
})

test("壊れた行・未知の type・必須欠け・id の重複に error を返し、落ちない", async () => {
  const h = harness()
  await h.waitFor((m) => m.type === "ready")
  h.write("{not json")
  h.write({ type: "nope", id: "z" })
  h.write({ type: "run" })
  h.write({ type: "run", id: "m" })
  h.write(run("dup", { modelId: "slow" }))
  h.write(run("dup", { modelId: "slow" }))
  const errors = () => h.sent.filter((m) => m.type === "error")
  while (errors().length < 4) await new Promise((r) => setTimeout(r, 5))
  assert.match(errors()[0].message, /invalid JSON/)
  assert.deepEqual([errors()[1].id, errors()[1].message], ["z", 'unknown message type: "nope"'])
  assert.match(errors()[2].message, /run.id is required/)
  assert.match(errors()[3].message, /run.prompt is required/)
  await h.waitFor((m) => m.type === "error" && m.id === "dup")
  h.write({ type: "abort", id: "dup" })
  const aborted = await h.waitFor((m) => m.type === "result" && m.id === "dup")
  assert.equal(aborted.reason, "aborted")
  h.input.end()
  await h.done
  assert.equal(h.exitCode(), 0)
})

test("stdin が閉じたら実行中の run を abort して終わる", async () => {
  const h = harness()
  await h.waitFor((m) => m.type === "ready")
  h.write(run("s", { modelId: "slow" }))
  await h.waitFor((m) => m.type === "event" && m.id === "s")
  h.input.end()
  await h.done
  assert.equal(h.sent.find((m) => m.type === "result" && m.id === "s").reason, "aborted")
  assert.equal(h.exitCode(), 0)
})

test("子プロセスとして起動: stdout には JSON Lines だけが出て、stdin を閉じると終わる", async () => {
  const child = spawn(process.execPath, [join(import.meta.dirname, "bridge.mjs")], { stdio: ["pipe", "pipe", "pipe"] })
  let stdout = ""
  child.stdout.on("data", (d) => { stdout += d })
  child.stdin.write('{"type":"bogus"}\n')
  child.stdin.end()
  const code = await new Promise((resolve) => child.on("exit", resolve))
  assert.equal(code, 0)
  const lines = stdout.trim().split("\n").map((l) => JSON.parse(l))
  assert.equal(lines[0].type, "ready")
  assert.equal(lines[0].sdkVersion, "0.2.0")
  assert.equal(lines[1].type, "error")
})
