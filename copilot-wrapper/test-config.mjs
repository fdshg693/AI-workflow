import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { loadConfig, resolveConfig } from "./lib/config.mjs";
const example = new URL("./config.example.toml", import.meta.url);
const sample = readFileSync(example, "utf8");
function withConfig(source, fn) {
  const dir = mkdtempSync(join(tmpdir(), "copilot-config-"));
  const path = join(dir, "config.toml");
  try {
    writeFileSync(path, source);
    return fn(path);
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}
test("example validates and aliases select providers", () => {
  const config = loadConfig(example.pathname);
  const local = resolveConfig({ model: "ollama" }, config, {});
  assert.equal(local.model, "llama3");
  assert.equal(local.provider.apiKey, undefined);
  const remote = resolveConfig({}, config, { COPILOT_BYOK_API_KEY: "secret" });
  assert.equal(remote.provider.apiKey, "secret");
  assert.equal(
    resolveConfig(
      { model: "ollama", baseUrl: "http://override.test" },
      config,
      { COPILOT_BYOK_MODEL: "standard", COPILOT_BYOK_BASE_URL: "" },
    ).provider.baseUrl,
    "http://override.test",
  );
  assert.throws(
    () => resolveConfig({ model: "old-id" }, config, {}),
    /COPILOT_BYOK_MODEL/,
  );
  assert.throws(() => resolveConfig({}, config, {}), /COPILOT_BYOK_API_KEY/);
});
test("invalid config fails with path and key", () => {
  for (const [source, pattern] of [
    [
      sample.replace('default = "standard"', 'default = "missing"'),
      /models.default/,
    ],
    [sample.replace("max_turns = 30", "max_turns = 0"), /limits.max_turns/],
    [
      sample.replace('provider = "openai"', 'provider = "missing"'),
      /models.standard.provider/,
    ],
    [
      sample.replace('type = "openai"', 'type = "invalid"'),
      /providers.openai.type/,
    ],
    [
      sample.replace(
        'api_key_env = "COPILOT_BYOK_API_KEY"',
        'api_key = "secret"',
      ),
      /providers.openai.api_key/,
    ],
  ])
    withConfig(source, (path) =>
      assert.throws(
        () => loadConfig(path),
        (error) => error.message.includes(path) && pattern.test(error.message),
      ),
    );
});
