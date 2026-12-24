import type { RuntimeConfig } from "../config/runtimeConfig";
import type {
  AgentVersionListOut,
  ApiErrorEnvelope,
  DiffCreateOut,
  DiffCreateRequest,
  DiffItemListOut,
  DiffItemOut,
  DiffJobListOut,
  DiffJobOut,
  FixtureSetDetailOut,
  FixtureSetListOut,
  RunEventListOut,
  RunEventOut,
  RunListOut,
  RunOut,
  ToolCallHistoryListOut,
} from "./types";

type QueryValue = string | number | boolean | undefined | null;
type QueryParams = Record<string, QueryValue>;

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details?: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    details?: Record<string, unknown>
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

function buildQuery(params?: QueryParams): string {
  if (!params) {
    return "";
  }
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") {
      continue;
    }
    search.set(key, String(value));
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

function parseErrorEnvelope(payload: unknown): ApiErrorEnvelope["error"] | null {
  if (payload === null || typeof payload !== "object" || Array.isArray(payload)) {
    return null;
  }
  const error = (payload as Record<string, unknown>).error;
  if (error === null || typeof error !== "object" || Array.isArray(error)) {
    return null;
  }
  const record = error as Record<string, unknown>;
  if (typeof record.code !== "string" || typeof record.message !== "string") {
    return null;
  }
  const details =
    record.details !== null &&
    typeof record.details === "object" &&
    !Array.isArray(record.details)
      ? (record.details as Record<string, unknown>)
      : undefined;
  return { code: record.code, message: record.message, details };
}

export class ApiClient {
  private readonly config: RuntimeConfig;
  private readonly fetchImpl: typeof fetch;

  constructor(
    config: RuntimeConfig,
    fetchImpl: typeof fetch = globalThis.fetch.bind(globalThis)
  ) {
    this.config = {
      ...config,
      apiBaseUrl: config.apiBaseUrl.replace(/\/+$/, ""),
    };
    this.fetchImpl = fetchImpl;
  }

  private async request<T>(
    path: string,
    options: {
      method?: string;
      query?: QueryParams;
      body?: unknown;
      headers?: Record<string, string>;
      signal?: AbortSignal;
    } = {}
  ): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (this.config.apiToken !== "") {
      headers.Authorization = `Bearer ${this.config.apiToken}`;
    }
    if (options.headers) {
      Object.assign(headers, options.headers);
    }
    let body: string | undefined;
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.body);
    }
    const url = `${this.config.apiBaseUrl}${path}${buildQuery(options.query)}`;

    let response: Response;
    try {
      response = await this.fetchImpl(url, {
        method: options.method ?? "GET",
        headers,
        body,
        signal: options.signal,
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        throw error;
      }
      throw new ApiError(0, "network_error", "Unable to reach the API.");
    }

    const text = await response.text();
    let payload: unknown = null;
    if (text !== "") {
      try {
        payload = JSON.parse(text);
      } catch {
        payload = null;
      }
    }

    if (!response.ok) {
      const parsed = parseErrorEnvelope(payload);
      if (parsed) {
        throw new ApiError(
          response.status,
          parsed.code,
          parsed.message,
          parsed.details
        );
      }
      throw new ApiError(
        response.status,
        "http_error",
        `API request failed with status ${response.status}.`
      );
    }
    if (payload === null) {
      throw new ApiError(
        response.status,
        "invalid_response",
        "API returned a non-JSON response."
      );
    }
    return payload as T;
  }

  listRuns(
    params: {
      status?: string;
      agentName?: string;
      triggerType?: string;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal
  ): Promise<RunListOut> {
    return this.request("/runs", {
      query: {
        status: params.status,
        agent_name: params.agentName,
        trigger_type: params.triggerType,
        limit: params.limit,
        offset: params.offset,
      },
      signal,
    });
  }

  getRun(runId: string, signal?: AbortSignal): Promise<RunOut> {
    return this.request(`/runs/${encodeURIComponent(runId)}`, { signal });
  }

  listRunEvents(
    runId: string,
    params: { limit?: number; offset?: number; afterSeq?: number } = {},
    signal?: AbortSignal
  ): Promise<RunEventListOut> {
    return this.request(`/runs/${encodeURIComponent(runId)}/events`, {
      query: {
        limit: params.limit,
        offset: params.offset,
        after_seq: params.afterSeq,
      },
      signal,
    });
  }

  createRun(
    body: {
      agent_name: string;
      agent_version: string;
      input: Record<string, unknown>;
    },
    idempotencyKey: string,
    signal?: AbortSignal
  ): Promise<RunOut> {
    return this.request("/runs", {
      method: "POST",
      body,
      headers: { "Idempotency-Key": idempotencyKey },
      signal,
    });
  }

  /**
   * Read the SSE event stream (`GET /runs/{id}/events/stream`) and invoke `onEvent` for
   * each `data:` frame in arrival order. Resolves when the server closes the stream.
   */
  async streamRunEvents(
    runId: string,
    params: { afterSeq?: number },
    onEvent: (event: RunEventOut) => void,
    signal?: AbortSignal
  ): Promise<void> {
    const headers: Record<string, string> = { Accept: "text/event-stream" };
    if (this.config.apiToken !== "") {
      headers.Authorization = `Bearer ${this.config.apiToken}`;
    }
    if (params.afterSeq !== undefined) {
      headers["Last-Event-ID"] = String(params.afterSeq);
    }
    const response = await this.fetchImpl(
      `${this.config.apiBaseUrl}/runs/${encodeURIComponent(runId)}/events/stream`,
      { headers, signal }
    );
    if (!response.ok) {
      throw new ApiError(
        response.status,
        "stream_error",
        `Event stream failed with status ${response.status}.`
      );
    }
    if (response.body === null) {
      return;
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) {
          break;
        }
        buffer += decoder.decode(value, { stream: true });
        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
          const block = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const dataLines: string[] = [];
          for (const rawLine of block.split("\n")) {
            const line = rawLine.endsWith("\r") ? rawLine.slice(0, -1) : rawLine;
            if (line.startsWith("data:")) {
              dataLines.push(line.slice(5).trimStart());
            }
          }
          if (dataLines.length > 0) {
            try {
              onEvent(JSON.parse(dataLines.join("\n")) as RunEventOut);
            } catch {
              // Ignore a malformed frame; history remains the source of truth.
            }
          }
          boundary = buffer.indexOf("\n\n");
        }
      }
    } finally {
      reader.releaseLock();
    }
  }

  listRunToolCalls(
    runId: string,
    signal?: AbortSignal
  ): Promise<ToolCallHistoryListOut> {
    return this.request(
      `/runs/${encodeURIComponent(runId)}/tool-calls`,
      { signal }
    );
  }

  listAgentVersions(
    agentName: string,
    signal?: AbortSignal
  ): Promise<AgentVersionListOut> {
    return this.request(
      `/agents/${encodeURIComponent(agentName)}/versions`,
      { signal }
    );
  }

  listFixtureSets(signal?: AbortSignal): Promise<FixtureSetListOut> {
    return this.request("/fixture-sets", { signal });
  }

  getFixtureSet(
    setId: string,
    params: { limit?: number; offset?: number } = {},
    signal?: AbortSignal
  ): Promise<FixtureSetDetailOut> {
    return this.request(`/fixture-sets/${encodeURIComponent(setId)}`, {
      query: { limit: params.limit, offset: params.offset },
      signal,
    });
  }

  listDiffs(
    params: { status?: string } = {},
    signal?: AbortSignal
  ): Promise<DiffJobListOut> {
    return this.request("/diffs", {
      query: { status: params.status },
      signal,
    });
  }

  getDiff(diffId: string, signal?: AbortSignal): Promise<DiffJobOut> {
    return this.request(`/diffs/${encodeURIComponent(diffId)}`, { signal });
  }

  createDiff(
    payload: DiffCreateRequest,
    signal?: AbortSignal
  ): Promise<DiffCreateOut> {
    return this.request("/diffs", {
      method: "POST",
      body: payload,
      signal,
    });
  }

  listDiffItems(
    diffId: string,
    params: { limit?: number; offset?: number; flag?: string } = {},
    signal?: AbortSignal
  ): Promise<DiffItemListOut> {
    return this.request(`/diffs/${encodeURIComponent(diffId)}/items`, {
      query: {
        flag: params.flag,
        limit: params.limit,
        offset: params.offset,
      },
      signal,
    });
  }

  getDiffItem(
    diffId: string,
    fixtureRef: string,
    signal?: AbortSignal
  ): Promise<DiffItemOut> {
    return this.request(
      `/diffs/${encodeURIComponent(diffId)}/items/${encodeURIComponent(fixtureRef)}`,
      { signal }
    );
  }
}
