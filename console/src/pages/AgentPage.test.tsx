import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ApiContext } from "../api/ApiContext";
import { ApiClient } from "../api/client";
import type { RunEventOut, RunOut } from "../api/types";
import { makeRun } from "../fixtures/runs";
import { AgentPage } from "./AgentPage";

const RUN_ID = "22222222-2222-2222-2222-222222222222";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function sseResponse(events: RunEventOut[]): Response {
  const body = events
    .map((event) => `id: ${event.seq}\ndata: ${JSON.stringify(event)}\n\n`)
    .join("");
  return new Response(body, {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

function makeEvent(
  seq: number,
  type: string,
  details: Record<string, unknown> = {}
): RunEventOut {
  return {
    id: `evt-${seq}`,
    run_id: RUN_ID,
    seq,
    type,
    from_status: null,
    to_status: null,
    attempt: 1,
    code: null,
    message: null,
    details,
    created_at: "2026-12-24T08:00:00Z",
  };
}

const AGENT_EVENTS: RunEventOut[] = [
  makeEvent(1, "run.created"),
  makeEvent(2, "run.started", {}),
  makeEvent(3, "agent.model_call", { step: 1, model: "gpt-6.2-sol", tool_count: 2 }),
  makeEvent(4, "agent.model_response", {
    step: 1,
    tool_names: ["search_policy"],
    prompt_tokens: 79,
    completion_tokens: 19,
  }),
  makeEvent(5, "tool.requested", {
    step: 1,
    tool_name: "search_policy",
    arguments_preview: '{"query": "late fee"}',
  }),
  makeEvent(6, "tool.result", {
    step: 1,
    tool_name: "search_policy",
    outcome: "succeeded",
    policy_effect: "allow",
    policy_rule_id: "rule-1",
    latency_ms: 42,
    audit_id: "audit-1",
    preview: '{"items": [{"id": "POL-001"}]}',
  }),
  makeEvent(7, "agent.answer", { step: 2, answer_preview: "The late fee is 5%." }),
  makeEvent(8, "run.succeeded"),
];

function succeededRun(overrides: Partial<RunOut> = {}): RunOut {
  return makeRun({
    id: RUN_ID,
    agent_name: "agent-demo",
    agent_version: "m7",
    input: { prompt: "What is the late fee?", max_steps: 5 },
    status: "succeeded",
    attempt: 1,
    output: {
      answer: "The late fee is 5% of the minimum payment (capped at 500,000 VND).",
      model: "gpt-6.2-sol",
      steps: 2,
      tool_calls: 1,
      usage: { prompt_tokens: 99, completion_tokens: 25 },
    },
    ...overrides,
  });
}

function makeHarness(overrides: { runStatus?: () => Partial<RunOut> } = {}) {
  const calls: Array<{ url: URL; init?: RequestInit }> = [];
  const fetchImpl = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    calls.push({ url, init });
    if (url.pathname === "/runs" && init?.method === "POST") {
      return jsonResponse(
        makeRun({
          id: RUN_ID,
          agent_name: "agent-demo",
          agent_version: "m7",
          input: { prompt: "What is the late fee?", max_steps: 5 },
          status: "queued",
        }),
        201
      );
    }
    if (url.pathname === `/runs/${RUN_ID}/events/stream`) {
      return sseResponse(AGENT_EVENTS);
    }
    if (url.pathname === `/runs/${RUN_ID}/events`) {
      const limit = Number(url.searchParams.get("limit") ?? "100");
      if (limit > 100) {
        return jsonResponse(
          { error: { code: "invalid_request", message: "limit must be at most 100" } },
          422
        );
      }
      return jsonResponse({ items: AGENT_EVENTS, limit, offset: 0, count: AGENT_EVENTS.length });
    }
    if (url.pathname === `/runs/${RUN_ID}`) {
      const overridesRun = overrides.runStatus?.() ?? {};
      return jsonResponse(succeededRun(overridesRun));
    }
    return jsonResponse({ error: { code: "not_found", message: "Unknown endpoint" } }, 404);
  };
  const client = new ApiClient(
    { apiBaseUrl: "http://api.test", apiToken: "runtime-token" },
    fetchImpl as typeof fetch
  );
  return { client, calls };
}

function renderAgent(client: ApiClient) {
  return render(
    <ApiContext.Provider value={client}>
      <MemoryRouter initialEntries={["/agent"]}>
        <Routes>
          <Route path="/agent" element={<AgentPage />} />
          <Route path="/runs/:runId" element={<h1>Run detail route</h1>} />
        </Routes>
      </MemoryRouter>
    </ApiContext.Provider>
  );
}

describe("AgentPage", () => {
  it("submits a prompt, streams the structured trace and shows the final answer", async () => {
    const user = userEvent.setup();
    const { client, calls } = makeHarness();
    renderAgent(client);

    const textarea = screen.getByLabelText("Prompt");
    await user.type(textarea, "What is the late fee?");
    await user.click(screen.getByRole("button", { name: "Run agent" }));

    const answer = await screen.findByTestId("final-answer");
    expect(answer).toHaveTextContent(
      "The late fee is 5% of the minimum payment (capped at 500,000 VND)."
    );

    const post = calls.find((call) => call.init?.method === "POST");
    expect(post?.url.pathname).toBe("/runs");
    const headers = post?.init?.headers as Record<string, string>;
    expect(headers["Idempotency-Key"]).toBeTruthy();
    expect(headers.Authorization).toBe("Bearer runtime-token");
    expect(JSON.parse(String(post?.init?.body))).toEqual({
      agent_name: "agent-demo",
      agent_version: "m7",
      input: { prompt: "What is the late fee?", max_steps: 5 },
    });
    expect(calls.some((call) => call.url.pathname === `/runs/${RUN_ID}/events/stream`)).toBe(
      true
    );

    const trace = await screen.findByRole("list", { name: "Agent trace events" });
    expect(within(trace).getByText("agent.model_call · step 1")).toBeInTheDocument();
    expect(within(trace).getByText("tool.requested · search_policy")).toBeInTheDocument();
    expect(within(trace).getByText("tool.result · search_policy")).toBeInTheDocument();
    expect(within(trace).getByText('{"items": [{"id": "POL-001"}]}')).toBeInTheDocument();
    expect(within(trace).getAllByText(/allow/).length).toBeGreaterThan(0);
    expect(within(trace).getByText("agent.answer · step 2")).toBeInTheDocument();
    expect(screen.getAllByText("gpt-6.2-sol").length).toBeGreaterThan(0);
    expect(screen.getByText("99 / 25")).toBeInTheDocument();
    expect(screen.getByText(/Hidden reasoning is never requested or shown/)).toBeInTheDocument();
  });

  it("does not submit a blank prompt and shows a validation hint", async () => {
    const user = userEvent.setup();
    const { client, calls } = makeHarness();
    renderAgent(client);
    await user.click(screen.getByRole("button", { name: "Use example prompt" }));
    expect(screen.getByLabelText("Prompt")).toHaveValue(
      "What is the late payment fee, and which accounts are more than 30 days past due? Use the tools."
    );
    await user.clear(screen.getByLabelText("Prompt"));
    expect(screen.getByRole("button", { name: "Run agent" })).toBeDisabled();
    expect(calls.length).toBe(0);
  });

  it("shows a safe error when the run cannot be created", async () => {
    const user = userEvent.setup();
    const fetchImpl = async () =>
      jsonResponse(
        { error: { code: "invalid_request", message: "prompt is too long" } },
        422
      );
    const client = new ApiClient(
      { apiBaseUrl: "http://api.test", apiToken: "" },
      fetchImpl as typeof fetch
    );
    renderAgent(client);
    await user.type(screen.getByLabelText("Prompt"), "hello");
    await user.click(screen.getByRole("button", { name: "Run agent" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("prompt is too long");
    expect(alert).toHaveTextContent("invalid_request");
  });

  it("shows a clear failure when the agent run fails", async () => {
    const user = userEvent.setup();
    const { client } = makeHarness({
      runStatus: () => ({
        status: "failed",
        output: null,
        error_code: "model_provider_error",
        error_message: "model provider call failed",
      }),
    });
    renderAgent(client);
    await user.type(screen.getByLabelText("Prompt"), "hello");
    await user.click(screen.getByRole("button", { name: "Run agent" }));
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Agent run did not answer");
    expect(alert).toHaveTextContent("model_provider_error");
    expect(alert).toHaveTextContent("model provider call failed");
  });
});
