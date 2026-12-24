export const RUNTIME_CONFIG_KEY = "__CONSOLE_CONFIG__";

export interface RuntimeConfig {
  apiBaseUrl: string;
  apiToken: string;
}

export class RuntimeConfigError extends Error {
  name = "RuntimeConfigError";
}

export function parseRuntimeConfig(raw: unknown): RuntimeConfig {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) {
    throw new RuntimeConfigError(
      "Runtime config is missing: load /config.js before the console bundle."
    );
  }
  const record = raw as Record<string, unknown>;
  const rawBase = record.apiBaseUrl;
  if (typeof rawBase !== "string" || rawBase.trim() === "") {
    throw new RuntimeConfigError("Runtime config apiBaseUrl must be a non-empty string.");
  }
  const apiBaseUrl = rawBase.trim().replace(/\/+$/, "");
  if (apiBaseUrl === "") {
    throw new RuntimeConfigError("Runtime config apiBaseUrl must be a non-empty string.");
  }
  const rawToken = record.apiToken;
  if (rawToken !== undefined && typeof rawToken !== "string") {
    throw new RuntimeConfigError("Runtime config apiToken must be a string.");
  }
  return {
    apiBaseUrl,
    apiToken: (rawToken ?? "").trim(),
  };
}

export function readWindowRuntimeConfig(
  scope: Record<string, unknown> = globalThis as unknown as Record<string, unknown>
): RuntimeConfig {
  return parseRuntimeConfig(scope[RUNTIME_CONFIG_KEY]);
}
