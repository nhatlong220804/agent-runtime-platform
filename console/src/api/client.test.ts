import { describe, expect, it, vi } from "vitest";

import { ApiClient, ApiError } from "./client";

type FetchCall = { url: string; init: RequestInit | undefined };

function fakeFetch(
  body: unknown,
  init: { status?: number } = {}
): { fetchImpl: typeof fetch; calls: FetchCall[] } {
  const calls: FetchCall[] = [];
  const fetchImpl = vi.fn(async (input: RequestInfo | URL, requestInit?: RequestInit) => {
    calls.push({ url: String(input), init: requestInit });
    const status = init.status ?? 200;
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }) as unknown as typeof fetch;
  return { fetchImpl, calls };
}

describe("ApiClient", () => {
  it("builds run list queries and sends the runtime bearer token", async () => {
    const { fetchImpl, calls } = fakeFetch({ items: [], limit: 10, offset: 20, count: 0 });
    const client = new ApiClient(
      { apiBaseUrl: "http://api.test/", apiToken: "runtime-token" },
      fetchImpl
    );
    const result = await client.listRuns({
      status: "succeeded",
      agentName: "rag-banking",
      triggerType: "diff",
      limit: 10,
      offset: 20,
    });
    expect(result).toEqual({ items: [], limit: 10, offset: 20, count: 0 });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe(
      "http://api.test/runs?status=succeeded&agent_name=rag-banking&trigger_type=diff&limit=10&offset=20"
    );
    const headers = calls[0].init?.headers as Record<string, string>;
    expect(headers.Authorization).toBe("Bearer runtime-token");
    expect(headers.Accept).toBe("application/json");
  });

  it("omits Authorization when the runtime token is empty", async () => {
    const { fetchImpl, calls } = fakeFetch({ items: [], limit: 20, offset: 0, count: 0 });
    const client = new ApiClient(
      { apiBaseUrl: "http://api.test", apiToken: "" },
      fetchImpl
    );
    await client.listRuns();
    const headers = calls[0].init?.headers as Record<string, string>;
    expect(headers.Authorization).toBeUndefined();
    expect(calls[0].url).toBe("http://api.test/runs");
  });

  it("supports diff endpoints, filters, encoded fixture refs and POST bodies", async () => {
    const { fetchImpl, calls } = fakeFetch({});
    const client = new ApiClient(
      { apiBaseUrl: "http://api.test", apiToken: "tok" },
      fetchImpl
    );
    await client.listDiffItems("diff-1", { flag: "new_failure", limit: 5, offset: 1 });
    await client.getDiffItem("diff-1", "q 001");
    await client.createDiff({
      base_version_id: "base",
      candidate_version_id: "candidate",
      fixture_set_id: "fixture",
      settings: { concurrency: 2 },
    });
    await client.listAgentVersions("rag-banking");
    await client.listFixtureSets();
    await client.listRunToolCalls("run-1");

    expect(calls[0].url).toBe(
      "http://api.test/diffs/diff-1/items?flag=new_failure&limit=5&offset=1"
    );
    expect(calls[1].url).toBe("http://api.test/diffs/diff-1/items/q%20001");
    expect(calls[2].url).toBe("http://api.test/diffs");
    expect(calls[2].init?.method).toBe("POST");
    const headers = calls[2].init?.headers as Record<string, string>;
    expect(headers["Content-Type"]).toBe("application/json");
    expect(calls[2].init?.body).toBe(
      JSON.stringify({
        base_version_id: "base",
        candidate_version_id: "candidate",
        fixture_set_id: "fixture",
        settings: { concurrency: 2 },
      })
    );
    expect(calls[3].url).toBe("http://api.test/agents/rag-banking/versions");
    expect(calls[4].url).toBe("http://api.test/fixture-sets");
    expect(calls[5].url).toBe("http://api.test/runs/run-1/tool-calls");
  });

  it("maps API error envelopes to ApiError", async () => {
    const { fetchImpl } = fakeFetch(
      { error: { code: "diff_not_found", message: "diff missing" } },
      { status: 404 }
    );
    const client = new ApiClient(
      { apiBaseUrl: "http://api.test", apiToken: "" },
      fetchImpl
    );
    await expect(client.getDiff("missing")).rejects.toMatchObject({
      name: "ApiError",
      status: 404,
      code: "diff_not_found",
      message: "diff missing",
    });
    try {
      await client.getDiff("missing");
    } catch (error) {
      expect(error).toBeInstanceOf(ApiError);
    }
  });

  it("maps non-JSON and network failures to ApiError without leaking details", async () => {
    const htmlFetch = vi.fn(async () => {
      return new Response("<html>bad gateway</html>", { status: 502 });
    }) as unknown as typeof fetch;
    const client = new ApiClient(
      { apiBaseUrl: "http://api.test", apiToken: "" },
      htmlFetch
    );
    await expect(client.getRun("run-1")).rejects.toMatchObject({
      status: 502,
      code: "http_error",
    });

    const networkFetch = vi.fn(async () => {
      throw new TypeError("fetch failed");
    }) as unknown as typeof fetch;
    const offline = new ApiClient(
      { apiBaseUrl: "http://api.test", apiToken: "" },
      networkFetch
    );
    await expect(offline.getRun("run-1")).rejects.toMatchObject({
      status: 0,
      code: "network_error",
    });
  });
});
