// Events are observed before send so that limits also apply while send is pending.
export async function runSession(
  session,
  prompt,
  config,
  write = (s) => process.stderr.write(s),
) {
  let finalEvent,
    reason,
    resolvedModel = null,
    finishReason = null,
    turns = 0,
    tokens = 0,
    inputTokens = 0,
    outputTokens = 0;
  let settle;
  const done = new Promise((resolve) => {
    settle = resolve;
  });
  let abortPromise;
  function stop(why) {
    if (reason) return;
    reason = why;
    abortPromise = Promise.resolve()
      .then(() => session.abort())
      .catch((error) => {
        write(`[abort] ${error.message}\n`);
      });
    settle();
  }
  session.on("assistant.turn_start", () => {
    if (++turns > config.limits.max_turns) stop("max_turns");
  });
  session.on("assistant.usage", ({ data }) => {
    resolvedModel = data.model ?? resolvedModel;
    finishReason = data.finishReason ?? finishReason;
    inputTokens += data.inputTokens ?? 0;
    outputTokens += data.outputTokens ?? 0;
    tokens = inputTokens + outputTokens;
    if (tokens >= config.limits.max_total_tokens) stop("budget");
  });
  session.on("assistant.message", (event) => {
    finalEvent = event;
  });
  if (config.streaming)
    session.on("assistant.message_delta", ({ data }) =>
      write(data.deltaContent),
    );
  session.on("session.idle", () => {
    if (!reason) {
      reason = finishReason ?? "completed";
      settle();
    }
  });
  session.on("session.shutdown", ({ data }) => {
    if (!reason) {
      reason = data.shutdownType === "error" ? "error" : "aborted";
      settle();
    }
  });
  session.on("session.error", ({ data }) => {
    write(`[session.error] ${data.message}\n`);
    if (!reason) {
      reason = "error";
      settle();
    }
  });
  const timer = setTimeout(
    () => stop("timeout"),
    config.limits.timeout_seconds * 1000,
  );
  try {
    Promise.resolve()
      .then(() => session.send({ prompt }))
      .catch((error) => {
        write(`[send] ${error.message}\n`);
        if (!reason) {
          reason = "error";
          settle();
        }
      });
    await done;
    if (abortPromise) await abortPromise;
  } finally {
    clearTimeout(timer);
  }
  let metrics = null;
  try {
    const m = await session.rpc.usage.getMetrics();
    metrics = {
      totalUserRequests: m.totalUserRequests,
      totalPremiumRequestCost: m.totalPremiumRequestCost,
      totalApiDurationMs: m.totalApiDurationMs,
      tokenDetails: m.tokenDetails,
      currentModel: m.currentModel,
    };
  } catch {
    /* Metrics are optional; event totals remain available. */
  }
  return {
    finalEvent,
    log: {
      requested_alias: config.alias,
      model_id: config.model,
      resolved_model: resolvedModel,
      provider: config.providerName,
      session_id: session.sessionId,
      turns,
      input_tokens: inputTokens,
      output_tokens: outputTokens,
      total_tokens: tokens,
      metrics,
      reason,
    },
  };
}
