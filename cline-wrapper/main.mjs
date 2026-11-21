import { createTool } from "@cline/sdk"
import { z } from "zod"
import { runAgent } from "./lib/agent-runner.mjs"
import { loadConfig, resolveModel } from "./lib/config.mjs"
import { ENV_PATH, loadDotenv, missingRequiredKeyMessage } from "./lib/dotenv.mjs"

loadDotenv(ENV_PATH)

const isSelfTest = process.argv.includes("--self-test")

const args = process.argv.slice(2).filter((a) => a !== "--self-test")
let modelArg = null
const promptParts = []
for (let i = 0; i < args.length; i++) {
  const a = args[i]
  if (a === "--model" || a === "-m") {
    if (!args[i + 1] || args[i + 1].startsWith("-")) throw new Error("--model requires an alias")
    modelArg = args[++i]
  } else {
    promptParts.push(a)
  }
}

const prompt =
  promptParts.join(" ") ||
  "Call the record_custom_tool_call tool with the message 'Cline custom tool is working', then briefly report its result."

const config = loadConfig()
const { alias, providerId, modelId, apiKeyEnv } = resolveModel(config, modelArg ?? undefined)
const apiKey = process.env[apiKeyEnv]
if (!isSelfTest && !apiKey) throw new Error(missingRequiredKeyMessage(apiKeyEnv, ENV_PATH))

let customToolCallCount = 0

const recordCustomToolCall = createTool({
  name: "record_custom_tool_call",
  description:
    "Record a short verification message and return a structured confirmation. Use this tool when the user asks you to verify that the custom tool works. This tool is read-only and has no external side effects.",
  inputSchema: z.object({
    message: z
      .string()
      .min(1)
      .max(200)
      .describe("The short message to record for this verification."),
  }),
  async execute(input) {
    customToolCallCount += 1
    return {
      ok: true,
      message: input.message,
      callNumber: customToolCallCount,
      calledAt: new Date().toISOString(),
    }
  },
})

if (isSelfTest) {
  const result = await recordCustomToolCall.execute({ message: "self-test" })
  process.stdout.write(`self-test=${JSON.stringify(result)}\n`)
  process.exit(0)
}

const result = await runAgent({
  apiKey,
  alias,
  providerId,
  modelId,
  maxIterations: config.limits.main_max_iterations,
  timeoutMs: config.limits.timeout_seconds * 1000,
  maxCostUsd: config.limits.max_cost_usd,
  maxTotalTokens: config.limits.max_total_tokens,
  tools: [recordCustomToolCall],
  prompt,
  // Demo streams the assistant reply as primary output.
  textStream: process.stdout,
})
if (result.status !== "completed") {
  throw result.error ?? new Error(`Agent run ${result.status}`)
}
process.stdout.write(`\nstatus=${result.status}\n`)
