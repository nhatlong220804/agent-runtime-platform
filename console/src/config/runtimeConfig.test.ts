import { describe, expect, it } from "vitest";

import {
  RUNTIME_CONFIG_KEY,
  RuntimeConfigError,
  parseRuntimeConfig,
  readWindowRuntimeConfig,
} from "./runtimeConfig";

describe("runtime config", () => {
  it("parses and trims runtime API base URL and token", () => {
    const config = parseRuntimeConfig({
      apiBaseUrl: "  http://localhost:8000///  ",
      apiToken: "  runtime-token  ",
    });
    expect(config).toEqual({
      apiBaseUrl: "http://localhost:8000",
      apiToken: "runtime-token",
    });
  });

  it("allows an empty token and relative base path", () => {
    expect(parseRuntimeConfig({ apiBaseUrl: "/api/", apiToken: "" })).toEqual({
      apiBaseUrl: "/api",
      apiToken: "",
    });
    expect(parseRuntimeConfig({ apiBaseUrl: "/api" })).toEqual({
      apiBaseUrl: "/api",
      apiToken: "",
    });
  });

  it("rejects missing or malformed runtime config", () => {
    for (const raw of [undefined, null, {}, { apiBaseUrl: "" }, { apiBaseUrl: "   " }]) {
      expect(() => parseRuntimeConfig(raw)).toThrow(RuntimeConfigError);
    }
    expect(() => parseRuntimeConfig({ apiBaseUrl: 42 })).toThrow(RuntimeConfigError);
    expect(() =>
      parseRuntimeConfig({ apiBaseUrl: "http://localhost:8000", apiToken: 42 })
    ).toThrow(RuntimeConfigError);
  });

  it("reads the runtime script global instead of build-time values", () => {
    const scope = {
      [RUNTIME_CONFIG_KEY]: {
        apiBaseUrl: "https://api.example.test",
        apiToken: "from-window",
      },
    };
    expect(readWindowRuntimeConfig(scope)).toEqual({
      apiBaseUrl: "https://api.example.test",
      apiToken: "from-window",
    });
    expect(() => readWindowRuntimeConfig({})).toThrow(RuntimeConfigError);
  });
});
