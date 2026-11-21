import { readFileSync } from "node:fs"
import { fileURLToPath } from "node:url"
import { resolve } from "node:path"
import { parse } from "smol-toml"

export const CONFIG_PATH = fileURLToPath(new URL("../config.toml", import.meta.url))

export function loadConfig(path = CONFIG_PATH) {
  path = resolve(path)
  const fail = (key, message) => { throw new Error(`${path}: ${key}: ${message}`) }
  let config
  try { config = parse(readFileSync(path, "utf8")) } catch (error) {
    if (error.code === "ENOENT") fail("config", "file not found; cp config.example.toml config.toml")
    fail("config", error.message)
  }
  function table(value, key, allowed) {
    if (!value || typeof value !== "object" || Array.isArray(value) || value instanceof Date) fail(key, "expected table")
    for (const k of Object.keys(value)) if (!allowed.includes(k)) fail(`${key}.${k}`, "unknown key")
  }
  function string(value, key) {
    if (typeof value !== "string" || !value.trim()) fail(key, "expected non-empty string")
  }
  table(config, "config", ["models", "providers", "limits"])
  if (!config.models || typeof config.models !== "object" || Array.isArray(config.models)) fail("models", "expected table")
  string(config.models.default, "models.default")
  if (!config.providers || typeof config.providers !== "object" || Array.isArray(config.providers)) fail("providers", "expected table")
  for (const [name, provider] of Object.entries(config.providers)) {
    table(provider, `providers.${name}`, ["api_key_env"])
    string(provider.api_key_env, `providers.${name}.api_key_env`)
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(provider.api_key_env)) fail(`providers.${name}.api_key_env`, "invalid environment variable name")
  }
  for (const [alias, model] of Object.entries(config.models)) {
    if (alias === "default") continue
    table(model, `models.${alias}`, ["id", "provider", "note"])
    string(model.id, `models.${alias}.id`)
    string(model.provider, `models.${alias}.provider`)
    if (model.note !== undefined) string(model.note, `models.${alias}.note`)
    if (!Object.hasOwn(config.providers, model.provider)) fail(`models.${alias}.provider`, "unknown provider")
  }
  if (!Object.hasOwn(config.models, config.models.default) || config.models.default === "default") fail("models.default", "unknown alias")
  const keys = ["main_max_iterations", "explorer_max_iterations", "answerer_max_iterations", "timeout_seconds", "max_cost_usd", "max_total_tokens"]
  table(config.limits, "limits", keys)
  for (const key of keys) {
    const n = config.limits[key]
    if (typeof n !== "number" || !Number.isFinite(n) || n <= 0 || (key !== "max_cost_usd" && !Number.isSafeInteger(n))) fail(`limits.${key}`, "expected positive " + (key === "max_cost_usd" ? "number" : "integer"))
  }
  if (config.limits.timeout_seconds > 2147483) fail("limits.timeout_seconds", "exceeds Node timer maximum")
  return { ...config, path }
}

export function resolveModel(config, alias = config.models.default) {
  if (!Object.hasOwn(config.models, alias) || alias === "default") {
    const choices = Object.keys(config.models).filter((key) => key !== "default").join(", ")
    throw new Error(`${config.path}: models: unknown alias ${JSON.stringify(alias)}; available: ${choices}. Put actual model IDs in the catalog's id field.`)
  }
  const model = config.models[alias]
  return { alias, providerId: model.provider, modelId: model.id, apiKeyEnv: config.providers[model.provider].api_key_env }
}
