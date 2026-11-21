import assert from "node:assert/strict"
import { runAgent } from "./lib/agent-runner.mjs"

let instance
class FakeAgent {
  constructor(options) { this.options = options; instance = this }
  subscribe(fn) { this.emit = fn; return () => { this.unsubscribed = true } }
  run() { return new Promise((resolve) => { this.finish = resolve; this.emit({ type: "run-started" }) }) }
  abort(reason) { this.abortReason = reason; this.finish({ status: "aborted", usage: this.usage, agentId: "agent", runId: "run", iterations: 1 }) }
}
const opts = { apiKey: "secret", providerId: "provider", modelId: "id", alias: "test", prompt: "test", maxIterations: 3, timeoutMs: 1000, maxCostUsd: 5, maxTotalTokens: 100, AgentClass: FakeAgent }
const originalWrite = process.stderr.write
let logs = ""
process.stderr.write = (chunk) => { logs += chunk; return true }
try {
  let pending = runAgent(opts)
  instance.usage = { inputTokens: 70, outputTokens: 30 }
  instance.emit({ type: "usage-updated", usage: instance.usage })
  await pending
  assert.equal(instance.abortReason, "budget")
  assert.equal(instance.unsubscribed, true)
  let record = JSON.parse(logs.trim())
  assert.equal(record.reason, "budget")
  assert.equal(record.cost, null)
  assert.equal(record.sessionId, instance.options.sessionId)
  assert.ok(!logs.includes("secret"))
  logs = ""
  pending = runAgent({ ...opts, timeoutMs: 5 })
  await pending
  assert.equal(instance.abortReason, "timeout")
  assert.equal(JSON.parse(logs.trim()).reason, "timeout")
  logs = ""
  pending = runAgent(opts)
  instance.emit({ type: "usage-updated", usage: { inputTokens: 1, outputTokens: 1, totalCost: 5 } })
  await pending
  assert.equal(instance.abortReason, "budget")
  logs = ""
  pending = runAgent(opts)
  instance.finish({ status: "failed", error: new Error("Agent runtime exceeded maxIterations"), iterations: 3 })
  await pending
  assert.equal(JSON.parse(logs.trim()).reason, "max_iterations")
} finally { process.stderr.write = originalWrite }
console.log("agent runner tests passed")
