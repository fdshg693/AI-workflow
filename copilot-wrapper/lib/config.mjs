import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parse } from "smol-toml";
import { ENV_PATH, missingRequiredKeyMessage } from "./dotenv.mjs";

export const CONFIG_PATH = fileURLToPath(
  new URL("../config.toml", import.meta.url),
);
const types = ["openai", "azure", "anthropic"];
const wires = ["completions", "responses"];
const nonempty = (v) => typeof v === "string" && v.trim().length > 0;
const present = (v) => (nonempty(v) ? v : undefined);

export function loadConfig(path = CONFIG_PATH) {
  path = resolve(path);
  const fail = (key, message) => {
    throw new Error(`${path}: ${key}: ${message}`);
  };
  let config;
  try {
    config = parse(readFileSync(path, "utf8"));
  } catch (error) {
    fail(
      "config",
      error.code === "ENOENT"
        ? "file not found; cp config.example.toml config.toml"
        : error.message,
    );
  }
  const table = (value, key, allowed) => {
    if (
      !value ||
      typeof value !== "object" ||
      Array.isArray(value) ||
      value instanceof Date
    )
      fail(key, "expected table");
    if (allowed)
      for (const k of Object.keys(value))
        if (!allowed.includes(k)) fail(`${key}.${k}`, "unknown key");
  };
  const string = (value, key) => {
    if (!nonempty(value)) fail(key, "expected non-empty string");
  };
  table(config, "config", ["models", "providers", "limits", "copilot"]);
  table(config.models, "models");
  string(config.models.default, "models.default");
  table(config.providers, "providers");
  for (const [name, p] of Object.entries(config.providers)) {
    const key = `providers.${name}`;
    table(p, key, [
      "type",
      "base_url",
      "wire_api",
      "api_key_env",
      "azure_api_version",
    ]);
    if (!types.includes(p.type))
      fail(`${key}.type`, `expected ${types.join(" / ")}`);
    string(p.base_url, `${key}.base_url`);
    try {
      const url = new URL(p.base_url);
      if (!["http:", "https:"].includes(url.protocol)) throw new Error();
    } catch {
      fail(`${key}.base_url`, "expected HTTP(S) URL");
    }
    if (
      p.wire_api !== undefined &&
      (!wires.includes(p.wire_api) || p.type === "anthropic")
    )
      fail(
        `${key}.wire_api`,
        "expected completions or responses for openai/azure",
      );
    if (
      p.api_key_env !== undefined &&
      (!nonempty(p.api_key_env) ||
        !/^[A-Za-z_][A-Za-z0-9_]*$/.test(p.api_key_env))
    )
      fail(`${key}.api_key_env`, "invalid environment variable name");
    if (p.azure_api_version !== undefined) {
      string(p.azure_api_version, `${key}.azure_api_version`);
      if (p.type !== "azure")
        fail(`${key}.azure_api_version`, "requires azure provider");
    }
  }
  for (const [alias, model] of Object.entries(config.models)) {
    if (alias === "default") continue;
    const key = `models.${alias}`;
    table(model, key, ["id", "provider", "note"]);
    string(model.id, `${key}.id`);
    string(model.provider, `${key}.provider`);
    if (model.note !== undefined) string(model.note, `${key}.note`);
    if (!Object.hasOwn(config.providers, model.provider))
      fail(`${key}.provider`, "unknown provider");
  }
  if (
    config.models.default === "default" ||
    !Object.hasOwn(config.models, config.models.default)
  )
    fail("models.default", "unknown alias");
  table(config.limits, "limits", [
    "timeout_seconds",
    "max_turns",
    "max_total_tokens",
  ]);
  for (const key of ["timeout_seconds", "max_turns", "max_total_tokens"])
    if (!Number.isSafeInteger(config.limits[key]) || config.limits[key] <= 0)
      fail(`limits.${key}`, "expected positive integer");
  if (config.limits.timeout_seconds > 2147483)
    fail("limits.timeout_seconds", "exceeds Node timer maximum");
  table(config.copilot, "copilot", ["use_logged_in_user"]);
  if (typeof config.copilot.use_logged_in_user !== "boolean")
    fail("copilot.use_logged_in_user", "expected boolean");
  return { ...config, path };
}

export function resolveConfig(flags, config = loadConfig(), env = process.env) {
  const alias =
    present(flags.model) ??
    present(env.COPILOT_BYOK_MODEL) ??
    config.models.default;
  if (alias === "default" || !Object.hasOwn(config.models, alias))
    throw new Error(
      `${config.path}: models: unknown alias ${JSON.stringify(alias)}; put actual model IDs in config.toml [models.<alias>].id and replace COPILOT_BYOK_MODEL in .env with the alias`,
    );
  const model = config.models[alias];
  const p = config.providers[model.provider];
  const type =
    present(flags.providerType) ??
    present(env.COPILOT_BYOK_PROVIDER_TYPE) ??
    p.type;
  const baseUrl =
    present(flags.baseUrl) ?? present(env.COPILOT_BYOK_BASE_URL) ?? p.base_url;
  const wireApi =
    present(flags.wireApi) ?? present(env.COPILOT_BYOK_WIRE_API) ?? p.wire_api;
  const azureVersion =
    present(flags.azureApiVersion) ??
    present(env.COPILOT_BYOK_AZURE_API_VERSION) ??
    p.azure_api_version;
  const apiKey =
    present(flags.apiKey) ??
    (p.api_key_env ? present(env[p.api_key_env]) : undefined);
  if (!types.includes(type))
    throw new Error(`provider type must be one of ${types.join(", ")}`);
  try {
    const url = new URL(baseUrl);
    if (!["http:", "https:"].includes(url.protocol)) throw new Error();
  } catch {
    throw new Error("base URL must be an HTTP(S) URL");
  }
  if (wireApi && (!wires.includes(wireApi) || type === "anthropic"))
    throw new Error(
      "wire API must be completions or responses for openai/azure",
    );
  if (azureVersion && type !== "azure")
    throw new Error("azure API version requires azure provider");
  if (
    flags.reasoningEffort &&
    !["low", "medium", "high", "xhigh", "max"].includes(flags.reasoningEffort)
  )
    throw new Error("invalid reasoning effort");
  if (p.api_key_env && !apiKey)
    throw new Error(missingRequiredKeyMessage(p.api_key_env, ENV_PATH));
  const loggedIn = present(env.COPILOT_USE_LOGGED_IN_USER);
  if (loggedIn && !["true", "false", "1", "0"].includes(loggedIn))
    throw new Error("COPILOT_USE_LOGGED_IN_USER must be true, false, 1 or 0");
  const provider = { type, baseUrl, apiKey };
  if (wireApi) provider.wireApi = wireApi;
  if (azureVersion) provider.azure = { apiVersion: azureVersion };
  return {
    alias,
    model: model.id,
    providerName: model.provider,
    provider,
    limits: config.limits,
    useLoggedInUser:
      flags.useLoggedInUser ??
      (loggedIn
        ? ["true", "1"].includes(loggedIn)
        : config.copilot.use_logged_in_user),
    gitHubToken:
      present(flags.gitHubToken) ?? present(env.COPILOT_GITHUB_TOKEN),
    reasoningEffort: flags.reasoningEffort,
    systemMessage: flags.system,
    streaming: flags.stream,
  };
}
