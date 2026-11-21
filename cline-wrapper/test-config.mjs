import assert from "node:assert/strict"
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { loadConfig, resolveModel } from "./lib/config.mjs"

const example = new URL("./config.example.toml", import.meta.url)
const text = readFileSync(example, "utf8")
const dir = mkdtempSync(join(tmpdir(), "cline-config-"))
const path = join(dir, "config.toml")
try {
  writeFileSync(path, text)
  const config = loadConfig(path)
  assert.equal(resolveModel(config).modelId, "cline-pass/minimax-m3")
  assert.equal(resolveModel(loadConfig(example.pathname)).apiKeyEnv, "CLINE_API_KEY")
  assert.throws(() => resolveModel(config, "cline-pass/minimax-m3"), /unknown alias.*catalog/)
  for (const [changed, error] of [
    [text.replace('default = "minimax-m3"', 'default = "missing"'), /models.default/],
    [text.replace('provider = "cline-pass"', 'provider = "missing"'), /models.minimax-m3.provider/],
    [text.replace('main_max_iterations = 3', 'main_max_iterations = 0'), /limits.main_max_iterations/],
    [text.replace('[limits]', '[limits]\nsecret_key = "oops"'), /limits.secret_key/],
    [text.replace('api_key_env = "CLINE_API_KEY"', 'api_key_env = 3'), /api_key_env/],
    [text + '\nunknown = 1', /limits.unknown/],
  ]) {
    writeFileSync(path, changed)
    assert.throws(() => loadConfig(path), error)
  }
  assert.throws(() => loadConfig(join(dir, "missing.toml")), /cp config.example.toml/)
} finally { rmSync(dir, { recursive: true, force: true }) }
console.log("config tests passed")
