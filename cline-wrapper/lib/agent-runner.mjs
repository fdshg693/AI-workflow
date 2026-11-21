import { randomUUID } from "node:crypto"
import { Agent } from "@cline/sdk"

export async function runAgent({ apiKey, providerId, modelId, alias, systemPrompt, tools, prompt, maxIterations, timeoutMs, maxCostUsd, maxTotalTokens, label, textStream = process.stderr, AgentClass = Agent }) {
  const sessionId = randomUUID()
  const agent = new AgentClass({ providerId, modelId, apiKey, systemPrompt, maxIterations, tools, sessionId })
  let abortReason
  let latestUsage
  let started = false
  const abort = (reason) => {
    if (!abortReason) { abortReason = reason; if (started) agent.abort(reason) }
  }
  const prefix = label ? `${label}:` : ""
  const unsubscribe = agent.subscribe((event) => {
    if (event.type === "run-started") { started = true; if (abortReason) agent.abort(abortReason) }
    else if (event.type === "assistant-text-delta") textStream.write(event.text ?? "")
    else if (event.type === "tool-started") process.stderr.write(`\n[${prefix}tool-started] ${event.toolCall.toolName}\n`)
    else if (event.type === "tool-finished") process.stderr.write(`[${prefix}tool-finished] ${event.toolCall.toolName}\n`)
    else if (event.type === "usage-updated") {
      latestUsage = event.usage
      const tokens = (event.usage.inputTokens ?? 0) + (event.usage.outputTokens ?? 0)
      if ((event.usage.totalCost != null && event.usage.totalCost >= maxCostUsd) || tokens >= maxTotalTokens) abort("budget")
    }
  })
  let result
  let thrown
  let timer
  try {
    const running = agent.run(prompt)
    timer = setTimeout(() => abort("timeout"), timeoutMs)
    result = await running
  } catch (error) { thrown = error } finally {
    clearTimeout(timer)
    unsubscribe()
    const reason = abortReason ?? (thrown ? "failed" : result?.status === "completed" ? "completed" : result?.status === "aborted" ? "aborted" : /Agent runtime exceeded maxIterations/i.test(result?.error?.message ?? "") ? "max_iterations" : "failed")
    const usage = result?.usage ?? latestUsage ?? null
    process.stderr.write(JSON.stringify({ label: label ?? null, alias, providerId, modelId, agentId: result?.agentId ?? null, runId: result?.runId ?? null, sessionId, iterations: result?.iterations ?? null, usage, cost: usage?.totalCost ?? null, reason }) + "\n")
  }
  if (thrown) throw thrown
  return result
}
