import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ApiContext } from "../api/ApiContext";
import { ApiClient } from "../api/client";
import {
  makeEvent,
  makeRun,
  makeToolCall,
  sampleEvents,
  sampleToolCalls,
} from "../fixtures/runs";
import { RunDetailPage } from "./RunDetailPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Handler = (url: URL, init?: RequestInit) => Response | Promise<Response>;

function makeHarness(handler: Handler) {
  const calls: Array<{ url: URL; init?: RequestInit }> = [];
  const fetchImpl = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    calls.push({ url, init });
    return handler(url, init);
  };
  const client = new ApiClient(
    { apiBaseUrl: "http://api.test", apiToken: "runtime-token" },
    fetchImpl as typeof fetch
  );
  return { client, calls };
}

function renderDetail(client: ApiClient, runId = "11111111-1111-1111-1111-111111111111") {
  return render(
    <ApiContext.Provider value={client}>
      <MemoryRouter initialEntries={[`/runs/${runId}`]}>
        <Routes>
          <Route path="/runs/:runId" element={<RunDetailPage />} />
          <Route path="/runs" element={<h1>Runs list route</h1>} />
        </Routes>
      </MemoryRouter>
    </ApiContext.Provider>
  );
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const RUN_ID = "11111111-1111-1111-1111-111111111111";

function detailHandlers(overrides: {
  run?: () => Response | Promise<Response>;
  events?: (url: URL) => Response | Promise<Response>;
  toolCalls?: () => Response | Promise<Response>;
}): Handler {
  return (url) => {
    if (url.pathname === `/runs/${RUN_ID}/events`) {
      if (overrides.events) {
        return overrides.events(url);
      }
      return jsonResponse({ items: sampleEvents, limit: 100, offset: 0, count: 4 });
    }
    if (url.pathname === `/runs/${RUN_ID}/tool-calls`) {
      if (overrides.toolCalls) {
        return overrides.toolCalls();
      }
      return jsonResponse({ run_id: RUN_ID, items: sampleToolCalls, count: 2 });
    }
    if (url.pathname === `/runs/${RUN_ID}`) {
      if (overrides.run) {
        return overrides.run();
      }
      return jsonResponse(
        makeRun({
          id: RUN_ID,
          status: "succeeded",
          agent_name: "rag-banking-assistant",
          agent_version: "1.2.0",
          attempt: 1,
          started_at: "2026-12-24T07:00:02Z",
          finished_at: "2026-12-24T07:00:04Z",
          trace_id: "trace-abc123",
          output: { answer: "raw answer text stays out of the summary" },
        })
      );
    }
    return jsonResponse({ error: { code: "not_found", message: "Unknown endpoint" } }, 404);
  };
}

describe("RunDetailPage", () => {
  it("shows loading states, then summary, strictly ordered timeline and compact tool calls", async () => {
    const pendingRun = deferred<Response>();
    const pendingEvents = deferred<Response>();
    const pendingTools = deferred<Response>();
    const { client, calls } = makeHarness(
      detailHandlers({
        run: () => pendingRun.promise,
        events: () => pendingEvents.promise,
        toolCalls: () => pendingTools.promise,
      })
    );
    const user = userEvent.setup();
    renderDetail(client);

    expect(screen.getByRole("status")).toHaveTextContent("Loading run");
    expect(screen.getByRole("link", { name: "Back to runs" })).toHaveAttribute("href", "/runs");

    pendingRun.resolve(
      jsonResponse(
        makeRun({
          id: RUN_ID,
          status: "succeeded",
          agent_name: "rag-banking-assistant",
          agent_version: "1.2.0",
          attempt: 1,
          started_at: "2026-12-24T07:00:02Z",
          finished_at: "2026-12-24T07:00:04Z",
          trace_id: "trace-abc123",
        })
      )
    );
    expect(
      await screen.findByRole("heading", { level: 1, name: /Run detail/i })
    ).toBeVisible();
    const summary = screen.getByRole("region", { name: "Status and failure class" });
    expect(within(summary).getByText("Succeeded", { selector: ".status-badge-label" })).toBeVisible();
    expect(within(summary).getByText("rag-banking-assistant")).toBeVisible();
    expect(within(summary).getByText("trace-abc123")).toBeVisible();
    expect(within(summary).getByText("None")).toBeVisible();
    expect(screen.getByText("Loading event timeline…")).toBeVisible();
    expect(screen.getByText("Loading tool calls…")).toBeVisible();

    // API returns events out of order; the page must render them by seq.
    pendingEvents.resolve(
      jsonResponse({
        items: [...sampleEvents].reverse(),
        limit: 100,
        offset: 0,
        count: 4,
      })
    );
    pendingTools.resolve(
      jsonResponse({
        run_id: RUN_ID,
        items: [
          ...sampleToolCalls,
          makeToolCall({
            id: "tc-raw",
            step: 3,
            tool_name: "raw_tool",
            latency_ms: 999,
            result_summary: { raw_output: "RAW_TOOL_OUTPUT_SECRET" },
          }),
        ],
        count: 3,
      })
    );

    const timeline = await screen.findByRole("list", { name: "Event timeline" });
    const items = within(timeline).getAllByRole("listitem");
    expect(items.map((item) => item.getAttribute("data-seq"))).toEqual(["1", "2", "3", "4"]);
    expect(items[0]).toHaveTextContent("run.created");
    expect(items[2]).toHaveTextContent("queued → running");
    expect(items[3]).toHaveTextContent("run.succeeded");

    const table = await screen.findByRole("table", { name: "Tool calls" });
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(4);
    expect(within(table).getByText("search_policy")).toBeVisible();
    expect(within(table).getByText("query_sql")).toBeVisible();
    expect(within(table).getByText("120 ms")).toBeVisible();
    expect(screen.queryByText("RAW_TOOL_OUTPUT_SECRET")).not.toBeInTheDocument();
    expect(screen.queryByText("raw answer text stays out of the summary")).not.toBeInTheDocument();

    // Events are requested with a bounded page size and no cursor first.
    const eventCall = calls.find((call) => call.url.pathname.endsWith("/events"));
    expect(eventCall?.url.searchParams.get("limit")).toBe("100");
    expect(eventCall?.url.searchParams.has("after_seq")).toBe(false);

    // Keyboard: the first Tab lands on the back-to-runs link.
    await user.tab();
    expect(screen.getByRole("link", { name: "Back to runs" })).toHaveFocus();
  });

  it("shows the run error state for an unknown run and links back to runs", async () => {
    const { client } = makeHarness(() =>
      jsonResponse({ error: { code: "run_not_found", message: "run missing not found" } }, 404)
    );
    renderDetail(client, "missing");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load run");
    expect(alert).toHaveTextContent("run missing not found");
    expect(alert).toHaveTextContent("run_not_found");
    expect(screen.getByRole("link", { name: "Back to runs" })).toHaveAttribute("href", "/runs");
    expect(screen.queryByRole("heading", { name: "Event timeline" })).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Tool calls" })).not.toBeInTheDocument();
  });

  it("keeps run summary and tool calls when the event timeline fails, and retries", async () => {
    let eventAttempts = 0;
    const { client, calls } = makeHarness(
      detailHandlers({
        events: () => {
          eventAttempts += 1;
          if (eventAttempts === 1) {
            return jsonResponse(
              { error: { code: "internal_error", message: "events unavailable" } },
              500
            );
          }
          return jsonResponse({ items: sampleEvents.slice(0, 2), limit: 100, offset: 0, count: 2 });
        },
      })
    );
    const user = userEvent.setup();
    renderDetail(client);

    const timelineSection = await screen.findByRole("region", { name: "Event timeline" });
    const alert = await within(timelineSection).findByRole("alert");
    expect(alert).toHaveTextContent("Could not load event timeline");
    expect(alert).toHaveTextContent("events unavailable");

    // Partial state: summary + tool calls still render.
    expect(screen.getByRole("region", { name: "Status and failure class" })).toBeVisible();
    const table = await screen.findByRole("table", { name: "Tool calls" });
    expect(within(table).getByText("search_policy")).toBeVisible();

    await user.click(within(timelineSection).getByRole("button", { name: "Retry timeline" }));
    const timeline = await screen.findByRole("list", { name: "Event timeline" });
    expect(within(timeline).getAllByRole("listitem")).toHaveLength(2);
    expect(within(timelineSection).queryByRole("alert")).not.toBeInTheDocument();
    expect(calls.filter((call) => call.url.pathname.endsWith("/events"))).toHaveLength(2);
  });

  it("renders distinct empty states for events and tool calls", async () => {
    const { client } = makeHarness(
      detailHandlers({
        events: () => jsonResponse({ items: [], limit: 100, offset: 0, count: 0 }),
        toolCalls: () => jsonResponse({ run_id: RUN_ID, items: [], count: 0 }),
      })
    );
    renderDetail(client);

    expect(await screen.findByText("No events recorded for this run.")).toBeVisible();
    expect(await screen.findByText("No tool calls recorded for this run.")).toBeVisible();
    expect(screen.queryByRole("list", { name: "Event timeline" })).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Tool calls" })).not.toBeInTheDocument();
  });

  it("fetches additional event pages with after_seq and orders the combined timeline", async () => {
    const firstPage = [makeEvent({ id: "e2", seq: 2, type: "run.queued" }), makeEvent({ id: "e1", seq: 1 })];
    const secondPage = [makeEvent({ id: "e3", seq: 3, type: "run.started", attempt: 1 })];
    const { client, calls } = makeHarness(
      detailHandlers({
        events: (url) => {
          const afterSeq = url.searchParams.get("after_seq");
          if (afterSeq === null) {
            return jsonResponse({ items: firstPage, limit: 2, offset: 0, count: 3 });
          }
          expect(afterSeq).toBe("2");
          return jsonResponse({ items: secondPage, limit: 2, offset: 0, count: 3 });
        },
        toolCalls: () => jsonResponse({ run_id: RUN_ID, items: [], count: 0 }),
      })
    );
    renderDetail(client);

    const timeline = await screen.findByRole("list", { name: "Event timeline" });
    expect(within(timeline).getAllByRole("listitem").map((li) => li.getAttribute("data-seq"))).toEqual([
      "1",
      "2",
      "3",
    ]);
    const eventCalls = calls.filter((call) => call.url.pathname.endsWith("/events"));
    expect(eventCalls).toHaveLength(2);
    expect(eventCalls[1].url.searchParams.get("after_seq")).toBe("2");
  });

  it("shows failure class details for a failed run", async () => {
    const { client } = makeHarness(
      detailHandlers({
        run: () =>
          jsonResponse(
            makeRun({
              id: RUN_ID,
              status: "failed",
              error_code: "agent_error",
              error_message: "Model rejected the request.",
              attempt: 3,
              max_attempts: 3,
            })
          ),
        events: () => jsonResponse({ items: [], limit: 100, offset: 0, count: 0 }),
        toolCalls: () => jsonResponse({ run_id: RUN_ID, items: [], count: 0 }),
      })
    );
    renderDetail(client);

    const summary = await screen.findByRole("region", { name: "Status and failure class" });
    expect(within(summary).getByText("Failed", { selector: ".status-badge-label" })).toBeVisible();
    expect(within(summary).getByText("agent_error")).toBeVisible();
    expect(within(summary).getByText("Model rejected the request.")).toBeVisible();
    expect(within(summary).getByText("3/3")).toBeVisible();
  });
});
