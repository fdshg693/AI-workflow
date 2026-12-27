// lib/runner.mjs のテスト。前半は AgentClass を偽物に差し替え、後半は本物の Agent に偽のモデルを渡す（API は呼ばない）。
import assert from "node:assert/strict"
import { mkdtempSync, readFileSync, realpathSync, writeFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { test } from "node:test"
import { Agent } from "@cline/agents"
import { startRun, terminalReason } from "./lib/runner.mjs"
import { makeTools } from "./lib/tools.mjs"

const baseRequest = {
  prompt: "p",
  systemPrompt: "sys",
  providerId: "cline-pass",
  modelId: "cline-pass/x",
  apiKey: "secret",
  limits: { maxIterations: 3, maxTotalTokens: 100, maxCostUsd: 5 },
}

function fakeAgentClass() {
  const state = {}
  class FakeAgent {
    constructor(options) {
      this.options = options
      state.agent = this
    }
    subscribe(fn) {
      this.emit = fn
      return () => {
        this.unsubscribed = true
      }
    }
    run() {
      return new Promise((resolve) => {
        this.finish = resolve
        if (!state.delayStart) this.emit({ type: "run-started" })
      })
    }
    abort(reason) {
      this.abortReason = reason
      this.finish({ status: "aborted", usage: this.usage, agentId: "agent", runId: "run", iterations: 1, outputText: "" })
    }
  }
  return { FakeAgent, state }
}

test("設定を Agent に渡す（apiKey は argv や出力に出さない）", () => {
  const { FakeAgent, state } = fakeAgentClass()
  startRun({ ...baseRequest, baseUrl: "https://example.test" }, { tools: ["t"], AgentClass: FakeAgent })
  const o = state.agent.options
  assert.equal(o.providerId, "cline-pass")
  assert.equal(o.modelId, "cline-pass/x")
  assert.equal(o.apiKey, "secret")
  assert.equal(o.baseUrl, "https://example.test")
  assert.equal(o.systemPrompt, "sys")
  assert.equal(o.maxIterations, 3)
  assert.deepEqual(o.tools, ["t"])
  assert.ok(o.sessionId)
})

test("トークン上限で abort して max_total_tokens", async () => {
  const { FakeAgent, state } = fakeAgentClass()
  const { promise } = startRun(baseRequest, { tools: [], AgentClass: FakeAgent })
  state.agent.usage = { inputTokens: 70, outputTokens: 30 }
  state.agent.emit({ type: "usage-updated", usage: state.agent.usage })
  const result = await promise
  assert.equal(state.agent.abortReason, "max_total_tokens")
  assert.equal(result.reason, "max_total_tokens")
  assert.deepEqual(result.usage, { inputTokens: 70, outputTokens: 30 })
  assert.equal(state.agent.unsubscribed, true)
  assert.ok(!JSON.stringify(result).includes("secret"))
})

test("費用上限で abort して max_cost_usd（未指定なら費用では止めない）", async () => {
  const { FakeAgent, state } = fakeAgentClass()
  const { promise } = startRun(baseRequest, { tools: [], AgentClass: FakeAgent })
  state.agent.emit({ type: "usage-updated", usage: { inputTokens: 1, outputTokens: 1, totalCost: 5 } })
  assert.equal((await promise).reason, "max_cost_usd")

  const noCost = { ...baseRequest, limits: { maxIterations: 3, maxTotalTokens: 100 } }
  const second = startRun(noCost, { tools: [], AgentClass: FakeAgent })
  state.agent.emit({ type: "usage-updated", usage: { inputTokens: 1, outputTokens: 1, totalCost: 999 } })
  assert.equal(state.agent.abortReason, undefined)
  state.agent.finish({ status: "completed", outputText: "done", usage: {}, iterations: 1 })
  const result = await second.promise
  assert.equal(result.reason, "completed")
  assert.equal(result.text, "done")
})

test("run-started 前の abort は覚えておき、run-started で改めて abort する", async () => {
  const { FakeAgent, state } = fakeAgentClass()
  state.delayStart = true
  const { promise, abort } = startRun(baseRequest, { tools: [], AgentClass: FakeAgent })
  abort()
  assert.equal(state.agent.abortReason, undefined)
  state.agent.emit({ type: "run-started" })
  assert.equal(state.agent.abortReason, "aborted")
  assert.equal((await promise).reason, "aborted")
})

test("イベントを text / tool / notice に変換する", async () => {
  const { FakeAgent, state } = fakeAgentClass()
  const events = []
  const { promise } = startRun(baseRequest, { tools: [], AgentClass: FakeAgent, onEvent: (e) => events.push(e) })
  state.agent.emit({ type: "assistant-text-delta", text: "ignored" })
  state.agent.emit({ type: "assistant-message", message: { content: [{ type: "text", text: "hi" }, { type: "tool-call" }] } })
  state.agent.emit({ type: "tool-started", toolCall: { toolName: "read_file" } })
  state.agent.emit({ type: "tool-started", toolCall: { toolName: "read_file", input: { path: "a" } } })
  state.agent.emit({ type: "status-notice", message: "retrying", metadata: { kind: "provider_error_retry" } })
  state.agent.finish({ status: "completed", outputText: "", usage: {}, iterations: 1 })
  await promise
  assert.deepEqual(events, [
    { kind: "text", text: "hi" },
    { kind: "tool", text: "read_file" }, // 入力が無ければ項目ごと付けない
    { kind: "tool", text: "read_file", input: { path: "a" } },
    { kind: "notice", text: "retrying", noticeKind: "provider_error_retry" },
  ])
})

test("ツールの結果は加工せずに流し、失敗は tool_error だけにする", async () => {
  const { FakeAgent, state } = fakeAgentClass()
  const events = []
  const { promise } = startRun(baseRequest, { tools: [], AgentClass: FakeAgent, onEvent: (e) => events.push(e) })
  const finished = (part, toolCall) => state.agent.emit({ type: "tool-finished", toolCall, message: { content: [{ type: "tool-result", ...part }] } })
  finished({ toolName: "read_file", output: { path: "a", content: "body" } })
  finished({ toolName: "write_file", isError: true, output: { error: "denied" } })
  finished({ output: "x" }, { toolName: "grep_search" })
  finished({ output: "x" })
  finished({ toolName: "list_files" })
  state.agent.emit({ type: "tool-finished" })
  state.agent.finish({ status: "completed", outputText: "", usage: {}, iterations: 1 })
  await promise
  assert.deepEqual(events, [
    { kind: "tool_result", text: "read_file", output: { path: "a", content: "body" } },
    { kind: "tool_error", text: "write_file: denied" },
    { kind: "tool_result", text: "grep_search", output: "x" }, // 結果に名前が無ければ、呼び出しから取る
    { kind: "tool_result", text: "", output: "x" },
    { kind: "tool_result", text: "list_files" },
  ])
})

test("全文ログはセッション開始時に作られ、必要なイベントだけを追記する", async () => {
  const { FakeAgent, state } = fakeAgentClass()
  const dir = mkdtempSync(join(tmpdir(), "cline-log-"))
  const events = []
  const { promise } = startRun({ ...baseRequest, sessionLogDir: dir }, { tools: [], AgentClass: FakeAgent, onEvent: (e) => events.push(e) })
  const id = events[0].sessionId
  const path = join(dir, `${id}.jsonl`)
  assert.equal(JSON.parse(readFileSync(path, "utf8").split("\n")[1]).text, "p")
  state.agent.emit({ type: "assistant-reasoning-delta", text: "thinking", snapshot: { secret: "secret" } })
  state.agent.emit({ type: "assistant-text-delta", text: "duplicate" })
  state.agent.emit({ type: "assistant-message", message: { content: [{ type: "text", text: "answer" }] } })
  state.agent.emit({ type: "tool-started", toolCall: { toolName: "read_file", input: { path: "a" } } })
  state.agent.emit({ type: "tool-finished", message: { content: [{ type: "tool-result", output: "contents" }] } })
  state.agent.finish({ status: "completed", outputText: "answer", usage: {}, iterations: 1 })
  assert.equal((await promise).sessionId, id)
  const raw = readFileSync(path, "utf8")
  const records = raw.trim().split("\n").map(JSON.parse)
  assert.deepEqual(records.map((r) => r.type), ["session", "user-message", "assistant-reasoning-delta", "assistant-message", "tool-started", "tool-finished", "session-end"])
  assert.equal(records.at(-1).reasoningAvailable, true)
  assert.match(raw, /contents/)
  assert.doesNotMatch(raw, /secret|duplicate/)
})

test("終了理由の判別", () => {
  assert.equal(terminalReason({ result: { status: "completed" } }), "completed")
  assert.equal(terminalReason({ result: { status: "aborted" } }), "aborted")
  assert.equal(terminalReason({ result: { status: "failed", error: new Error("Agent runtime exceeded maxIterations (3)") } }), "max_iterations")
  assert.equal(terminalReason({ result: { status: "failed", error: new Error("boom") } }), "failed")
  assert.equal(terminalReason({ thrown: new Error("x") }), "failed")
  assert.equal(terminalReason({ abortReason: "max_total_tokens", result: { status: "aborted" } }), "max_total_tokens")
})

test("例外は failed として結果に入れる", async () => {
  class Throwing {
    subscribe() {
      return () => {}
    }
    async run() {
      throw new Error("kaboom")
    }
  }
  const result = await startRun(baseRequest, { tools: [], AgentClass: Throwing }).promise
  assert.equal(result.reason, "failed")
  assert.equal(result.error, "kaboom")
})

// --- 本物の Agent に偽のモデルを渡す（SDK 0.2.0 の挙動の確認） ---

/** 台本どおりに応答するモデル。turns の各要素が 1 回のモデル呼び出しの出力。 */
function scriptedModel(turns) {
  let i = 0
  return {
    requests: [],
    async *stream(request) {
      this.requests.push(request)
      const turn = turns[Math.min(i++, turns.length - 1)]
      for (const event of turn) yield event
    },
  }
}

const toolCall = (id, toolName, input) => ({ type: "tool-call-delta", toolCallId: id, toolName, input, inputText: JSON.stringify(input) })
const finish = (reason) => ({ type: "finish", reason })

function realAgentWith(model) {
  return class extends Agent {
    constructor(config) {
      const { providerId, modelId, apiKey, baseUrl, ...rest } = config
      super({ ...rest, model })
    }
  }
}

function workdir() {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "cline-runner-")))
  writeFileSync(join(root, "todo.json"), "{}\n")
  return root
}

test("本物の Agent: ツールで書き、保護ファイルの拒否はエラー結果になって実行が続き、最後のテキストで completed", async () => {
  const root = workdir()
  const model = scriptedModel([
    [toolCall("c1", "write_file", { path: "todo.json", content: "hacked" }), toolCall("c2", "write_file", { path: "out.txt", content: "ok" }), { type: "usage", usage: { inputTokens: 10, outputTokens: 5 } }, finish("tool-calls")],
    [{ type: "text-delta", text: "all done" }, { type: "usage", usage: { inputTokens: 20, outputTokens: 5 } }, finish("stop")],
  ])
  const { tools } = makeTools({ workdir: root, protectedPaths: [join(root, "todo.json")], allowWrite: true })
  const events = []
  const result = await startRun(baseRequest, { tools, AgentClass: realAgentWith(model), onEvent: (e) => events.push(e) }).promise
  assert.equal(result.reason, "completed", result.error)
  assert.equal(result.text, "all done")
  assert.equal(readFileSync(join(root, "out.txt"), "utf-8"), "ok")
  assert.equal(readFileSync(join(root, "todo.json"), "utf-8"), "{}\n")
  const toolResults = model.requests[1].messages.flatMap((m) => m.content).filter((p) => p.type === "tool-result")
  assert.equal(toolResults.length, 2)
  assert.equal(toolResults[0].isError, true)
  assert.match(JSON.stringify(toolResults[0].output), /not allowed/)
  assert.deepEqual(events.filter((e) => e.kind === "tool").map((e) => e.text), ["write_file", "write_file"])
  assert.deepEqual(events.filter((e) => e.kind === "tool_error"), [
    { kind: "tool_error", text: "write_file: access to this file is not allowed: todo.json" },
  ])
  const okResults = events.filter((e) => e.kind === "tool_result")
  assert.deepEqual(okResults.map((e) => [e.text, e.output.path]), [["write_file", "out.txt"]])
  assert.deepEqual(events.filter((e) => e.kind === "text").map((e) => e.text), ["all done"])
  assert.equal(result.usage.inputTokens + result.usage.outputTokens, 40)
})

test("本物の Agent: maxIterations 超過は max_iterations", async () => {
  const root = workdir()
  const model = scriptedModel([[toolCall("c", "list_files", {}), finish("tool-calls")]])
  const { tools } = makeTools({ workdir: root, allowWrite: false })
  const request = { ...baseRequest, limits: { maxIterations: 2, maxTotalTokens: 1e9 } }
  const result = await startRun(request, { tools, AgentClass: realAgentWith(model) }).promise
  assert.equal(result.reason, "max_iterations")
  assert.equal(result.sdkStatus, "failed")
})

test("本物の Agent: 累計トークンが上限に達したら abort して max_total_tokens", async () => {
  const root = workdir()
  const model = scriptedModel([[toolCall("c", "list_files", {}), { type: "usage", usage: { inputTokens: 80, outputTokens: 30 } }, finish("tool-calls")]])
  const { tools } = makeTools({ workdir: root, allowWrite: false })
  const result = await startRun(baseRequest, { tools, AgentClass: realAgentWith(model) }).promise
  assert.equal(result.reason, "max_total_tokens")
  assert.equal(result.sdkStatus, "aborted")
})
