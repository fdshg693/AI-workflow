// Agent を 1 回実行する。
// 進捗はコールバック（onEvent）、結果は戻り値で返す。AgentClass を差し替えれば SDK を呼ばずにテストできる。

import { randomUUID } from "node:crypto"
import { appendFileSync, mkdirSync, writeFileSync } from "node:fs"
import { join } from "node:path"

const MAX_ITERATIONS_RE = /exceeded maxIterations/i

function totalTokens(usage) {
  return (usage?.inputTokens ?? 0) + (usage?.outputTokens ?? 0)
}

/** 終了理由: completed / max_iterations / max_total_tokens / max_cost_usd / aborted / failed */
export function terminalReason({ abortReason, result, thrown }) {
  if (abortReason) return abortReason
  if (thrown || !result) return "failed"
  if (result.status === "completed") return "completed"
  if (result.status === "aborted") return "aborted"
  if (MAX_ITERATIONS_RE.test(result.error?.message ?? "")) return "max_iterations"
  return "failed"
}

function assistantText(message) {
  return (message?.content ?? [])
    .filter((part) => part?.type === "text" && part.text)
    .map((part) => part.text)
    .join("")
}

/**
 * @param {object} request  プロトコルの run 要求（prompt / systemPrompt / providerId / modelId / apiKey / baseUrl / limits）
 * @param {{ tools: unknown[], onEvent?: (event: { kind: string, text: string, input?: unknown, output?: unknown }) => void, AgentClass: Function }} deps
 * @returns {{ promise: Promise<object>, abort: (reason?: string) => void }}
 */
export function startRun(request, { tools, onEvent = () => {}, AgentClass }) {
  const limits = request.limits ?? {}
  const sessionId = randomUUID()
  let logPath
  let hasReasoning = false
  if (request.sessionLogDir) {
    mkdirSync(request.sessionLogDir, { recursive: true, mode: 0o700 })
    logPath = join(request.sessionLogDir, `${sessionId}.jsonl`)
    writeFileSync(logPath, "", { flag: "wx", mode: 0o600 })
  }
  const log = (record) => {
    if (logPath) appendFileSync(logPath, JSON.stringify(record) + "\n")
  }
  log({ type: "session", sessionId })
  log({ type: "user-message", text: request.prompt })
  if (logPath) onEvent({ kind: "session", text: "", sessionId })
  const config = {
    providerId: request.providerId,
    modelId: request.modelId,
    systemPrompt: request.systemPrompt ?? undefined,
    maxIterations: limits.maxIterations,
    tools,
    sessionId,
  }
  if (request.apiKey) config.apiKey = request.apiKey
  if (request.baseUrl) config.baseUrl = request.baseUrl
  const agent = new AgentClass(config)

  let abortReason
  let started = false
  let latestUsage
  // run-started より前の abort() は SDK が無視する（0.2.0 で確認）。覚えておき run-started で改めて abort する
  const abort = (reason = "aborted") => {
    if (abortReason) return
    abortReason = reason
    if (started) agent.abort(reason)
  }

  const unsubscribe = agent.subscribe((event) => {
    switch (event.type) {
      case "run-started":
        started = true
        if (abortReason) agent.abort(abortReason)
        break
      case "assistant-message": {
        const text = assistantText(event.message)
        if (text) log({ type: "assistant-message", text })
        if (text) onEvent({ kind: "text", text })
        break
      }
      case "tool-started":
        log({ type: "tool-started", toolCall: { toolCallId: event.toolCall?.toolCallId, toolName: event.toolCall?.toolName, input: event.toolCall?.input } })
        onEvent({
          kind: "tool",
          text: event.toolCall?.toolName ?? "",
          ...(event.toolCall?.input === undefined ? {} : { input: event.toolCall.input }),
        })
        break
      case "tool-finished": {
        log({ type: "tool-finished", content: event.message?.content?.filter((part) => part.type === "tool-result") })
        for (const part of event.message?.content ?? []) {
          if (part.type !== "tool-result") continue
          const name = part.toolName ?? event.toolCall?.toolName
          if (part.isError) onEvent({ kind: "tool_error", text: `${name}: ${part.output?.error ?? "tool failed"}` })
          else onEvent({ kind: "tool_result", text: name ?? "", ...(part.output === undefined ? {} : { output: part.output }) })
        }
        break
      }
      case "assistant-reasoning-delta":
        if (event.text) {
          hasReasoning = true
          log({ type: "assistant-reasoning-delta", text: event.text })
        }
        break
      case "status-notice":
        onEvent({ kind: "notice", text: event.message ?? "", noticeKind: event.metadata?.kind ?? null })
        break
      case "usage-updated": {
        latestUsage = event.usage // 実行全体の累計
        if (limits.maxTotalTokens != null && totalTokens(event.usage) >= limits.maxTotalTokens) abort("max_total_tokens")
        else if (limits.maxCostUsd != null && (event.usage?.totalCost ?? 0) >= limits.maxCostUsd) abort("max_cost_usd")
        break
      }
    }
  })

  const promise = (async () => {
    let result
    let thrown
    try {
      result = await agent.run(request.prompt)
    } catch (error) {
      thrown = error
    } finally {
      unsubscribe()
    }
    const usage = result?.usage ?? latestUsage ?? null
    log({ type: "session-end", reason: terminalReason({ abortReason, result, thrown }), reasoningAvailable: hasReasoning })
    return {
      reason: terminalReason({ abortReason, result, thrown }),
      sdkStatus: result?.status ?? null,
      error: thrown?.message ?? result?.error?.message ?? null,
      iterations: result?.iterations ?? null,
      usage,
      cost: usage?.totalCost ?? null,
      text: result?.outputText ?? "",
      agentId: result?.agentId ?? null,
      runId: result?.runId ?? null,
      sessionId,
    }
  })()

  return { promise, abort }
}
