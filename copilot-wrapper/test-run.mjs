import { test } from "node:test";
import assert from "node:assert/strict";
import { runSession } from "./lib/run.mjs";
function fake(events) {
  const handlers = {};
  return {
    sessionId: "s",
    aborted: 0,
    on(name, fn) {
      handlers[name] = fn;
    },
    async send() {
      for (const [name, data] of events) handlers[name]?.({ data });
    },
    async abort() {
      this.aborted++;
    },
    rpc: {
      usage: {
        async getMetrics() {
          return { totalUserRequests: 1 };
        },
      },
    },
  };
}
const config = {
  alias: "x",
  model: "id",
  providerName: "p",
  limits: { timeout_seconds: 0.02, max_turns: 1, max_total_tokens: 10 },
};
test("records successful usage and resolved model", async () => {
  const session = fake([
    ["assistant.turn_start", {}],
    [
      "assistant.usage",
      {
        model: "resolved",
        inputTokens: 2,
        outputTokens: 3,
        finishReason: "stop",
      },
    ],
    ["assistant.message", { content: "hi" }],
    ["session.idle", {}],
  ]);
  const { log, finalEvent } = await runSession(session, "hi", config);
  assert.equal(log.reason, "stop");
  assert.equal(log.total_tokens, 5);
  assert.equal(log.resolved_model, "resolved");
  assert.equal(finalEvent.data.content, "hi");
});
test("aborts on token and turn limits and timeout", async () => {
  for (const [events, reason] of [
    [[["assistant.usage", { model: "id", inputTokens: 10 }]], "budget"],
    [
      [
        ["assistant.turn_start", {}],
        ["assistant.turn_start", {}],
      ],
      "max_turns",
    ],
    [[], "timeout"],
  ]) {
    const session = fake(events);
    const { log } = await runSession(session, "hi", config, () => {});
    assert.equal(log.reason, reason);
    assert.equal(session.aborted, 1);
  }
});
