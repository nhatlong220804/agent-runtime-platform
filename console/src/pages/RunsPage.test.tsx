import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ApiContext } from "../api/ApiContext";
import { ApiClient } from "../api/client";
import { makeRun, makeRunList, sampleRuns } from "../fixtures/runs";
import { RunsPage } from "./RunsPage";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Handler = (url: URL, init?: RequestInit) => Response | Promise<Response>;

interface Harness {
  client: ApiClient;
  calls: Array<{ url: URL; init?: RequestInit; signal?: AbortSignal | null }>;
}

function makeHarness(handler: Handler): Harness {
  const calls: Harness["calls"] = [];
  const fetchImpl = async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    calls.push({ url, init, signal: init?.signal ?? null });
    return handler(url, init);
  };
  const client = new ApiClient(
    { apiBaseUrl: "http://api.test", apiToken: "runtime-token" },
    fetchImpl as typeof fetch
  );
  return { client, calls };
}

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
}

function renderRuns(client: ApiClient, initialEntry = "/runs") {
  return render(
    <ApiContext.Provider value={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route
            path="/runs"
            element={
              <>
                <RunsPage />
                <LocationProbe />
              </>
            }
          />
          <Route path="/runs/:runId" element={<h1>Run detail route</h1>} />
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

describe("RunsPage", () => {
  it("shows a loading state, then runs with status text, links and count", async () => {
    const pending = deferred<Response>();
    const { client, calls } = makeHarness(() => pending.promise);
    renderRuns(client);

    expect(screen.getByRole("status")).toHaveTextContent("Loading runs");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();

    pending.resolve(jsonResponse(makeRunList(sampleRuns)));
    const table = await screen.findByRole("table", { name: "Runs" });
    const rows = within(table).getAllByRole("row");
    // header + seven runs
    expect(rows).toHaveLength(8);
    for (const run of sampleRuns) {
      expect(within(table).getByText(run.id, { exact: false })).toBeVisible();
    }
    for (const label of [
      "Queued",
      "Running",
      "Blocked",
      "Succeeded",
      "Failed",
      "Timed out",
      "Cancelled",
    ]) {
      expect(within(table).getAllByText(label, { selector: ".status-badge-label" }).length).toBeGreaterThan(0);
    }
    expect(within(table).getByRole("link", { name: /run-succeeded/ })).toHaveAttribute(
      "href",
      "/runs/run-succeeded"
    );
    expect(screen.getByText("Showing 1–7 of 7 runs")).toBeVisible();
    expect(calls[0].url.pathname).toBe("/runs");
    expect(calls[0].url.searchParams.get("limit")).toBe("20");
    expect(calls[0].url.searchParams.get("offset")).toBe("0");
    expect((calls[0].init?.headers as Record<string, string>).Authorization).toBe(
      "Bearer runtime-token"
    );
  });

  it("applies URL filters to the API request, form values, pagination and links", async () => {
    const { client, calls } = makeHarness((url) => {
      const offset = Number(url.searchParams.get("offset") ?? "0");
      return jsonResponse(
        makeRunList([makeRun({ id: `run-page-${offset}`, status: "failed" })], {
          limit: 20,
          offset,
          count: 45,
        })
      );
    });
    renderRuns(client, "/runs?status=failed&agent=rag-banking&trigger=diff&offset=20");

    const table = await screen.findByRole("table", { name: "Runs" });
    expect(within(table).getByText("run-page-20")).toBeVisible();
    const first = calls[0].url;
    expect(first.searchParams.get("status")).toBe("failed");
    expect(first.searchParams.get("agent_name")).toBe("rag-banking");
    expect(first.searchParams.get("trigger_type")).toBe("diff");
    expect(first.searchParams.get("offset")).toBe("20");
    expect(screen.getByLabelText("Status")).toHaveValue("failed");
    expect(screen.getByLabelText("Agent")).toHaveValue("rag-banking");
    expect(screen.getByLabelText("Trigger")).toHaveValue("diff");
    expect(screen.getByText("Showing 21–21 of 45 runs")).toBeVisible();

    const prev = screen.getByRole("button", { name: "Previous page" });
    const next = screen.getByRole("button", { name: "Next page" });
    expect(prev).toBeEnabled();
    expect(next).toBeEnabled();

    // 45 total, offset 20, page size 20 -> page 2 of 3
    expect(screen.getByText("Page 2 of 3")).toBeVisible();
  });

  it("paginates with Previous/Next and updates the URL offset", async () => {
    const { client, calls } = makeHarness((url) => {
      const offset = Number(url.searchParams.get("offset") ?? "0");
      return jsonResponse(
        makeRunList([makeRun({ id: `run-page-${offset}` })], {
          limit: 20,
          offset,
          count: 45,
        })
      );
    });
    const user = userEvent.setup();
    renderRuns(client, "/runs?status=succeeded");

    await screen.findByText("run-page-0");
    expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Next page" })).toBeEnabled();
    expect(screen.getByText("Page 1 of 3")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByText("run-page-20");
    expect(screen.getByTestId("location")).toHaveTextContent(
      "/runs?status=succeeded&offset=20"
    );
    expect(calls.at(-1)?.url.searchParams.get("offset")).toBe("20");
    expect(screen.getByText("Page 2 of 3")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Previous page" }));
    await screen.findByText("run-page-0");
    expect(screen.getByTestId("location")).toHaveTextContent("/runs?status=succeeded");
  });

  it("submits the filter form (reset offset) and clears filters with Reset", async () => {
    const { client, calls } = makeHarness((url) =>
      jsonResponse(makeRunList(sampleRuns.slice(0, 1), { offset: Number(url.searchParams.get("offset") ?? 0) }))
    );
    const user = userEvent.setup();
    renderRuns(client, "/runs?status=succeeded&offset=40");
    await screen.findByRole("table", { name: "Runs" });

    await user.selectOptions(screen.getByLabelText("Status"), "failed");
    await user.type(screen.getByLabelText("Agent"), "rag-banking");
    await user.selectOptions(screen.getByLabelText("Trigger"), "diff");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    await vi.waitFor(() => {
      expect(screen.getByTestId("location")).toHaveTextContent(
        "/runs?status=failed&agent=rag-banking&trigger=diff"
      );
    });
    const filtered = calls.at(-1)!.url;
    expect(filtered.searchParams.get("status")).toBe("failed");
    expect(filtered.searchParams.get("agent_name")).toBe("rag-banking");
    expect(filtered.searchParams.get("trigger_type")).toBe("diff");
    expect(filtered.searchParams.get("offset")).toBe("0");

    await user.click(screen.getByRole("button", { name: "Reset filters" }));
    await vi.waitFor(() => {
      expect(screen.getByTestId("location")).toHaveTextContent("/runs");
    });
    expect(screen.getByLabelText("Status")).toHaveValue("");
    expect(screen.getByLabelText("Agent")).toHaveValue("");
    expect(screen.getByLabelText("Trigger")).toHaveValue("");
    const resetUrl = calls.at(-1)!.url;
    expect(resetUrl.searchParams.has("status")).toBe(false);
    expect(resetUrl.searchParams.has("agent_name")).toBe(false);
    expect(resetUrl.searchParams.has("trigger_type")).toBe(false);
  });

  it("renders a distinct empty state when no runs match", async () => {
    const { client } = makeHarness(() => jsonResponse(makeRunList([], { count: 0 })));
    renderRuns(client, "/runs?agent=missing");
    expect(await screen.findByText("No runs match these filters.")).toBeVisible();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByText(/Showing 0 of 0 runs/)).toBeVisible();
  });

  it("shows an error alert and retries on demand", async () => {
    let attempts = 0;
    const { client, calls } = makeHarness(() => {
      attempts += 1;
      if (attempts === 1) {
        return jsonResponse(
          { error: { code: "queue_unavailable", message: "database unavailable" } },
          503
        );
      }
      return jsonResponse(makeRunList(sampleRuns.slice(0, 2)));
    });
    const user = userEvent.setup();
    renderRuns(client);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load runs");
    expect(alert).toHaveTextContent("database unavailable");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Retry" }));
    await screen.findByRole("table", { name: "Runs" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(calls).toHaveLength(2);
  });

  it("shows loading instead of stale rows and aborts the previous request on filter change", async () => {
    const pendingSecond = deferred<Response>();
    const signals: Array<AbortSignal | null> = [];
    let request = 0;
    const { client } = makeHarness((_url, init) => {
      signals.push(init?.signal ?? null);
      request += 1;
      if (request === 1) {
        return jsonResponse(makeRunList([makeRun({ id: "stale-run", status: "succeeded" })]));
      }
      return pendingSecond.promise;
    });
    const user = userEvent.setup();
    renderRuns(client, "/runs?status=succeeded");
    await screen.findByText("stale-run");

    await user.selectOptions(screen.getByLabelText("Status"), "failed");
    await user.click(screen.getByRole("button", { name: "Apply filters" }));

    expect(screen.getByRole("status")).toHaveTextContent("Loading runs");
    expect(screen.queryByText("stale-run")).not.toBeInTheDocument();
    expect(signals[0]?.aborted).toBe(true);

    pendingSecond.resolve(jsonResponse(makeRunList([makeRun({ id: "fresh-run", status: "failed" })])));
    expect(await screen.findByText("fresh-run")).toBeVisible();
  });

  it("renders hostile agent names as text, never HTML", async () => {
    const hostile = '<img src=x onerror="window.__xss=1">';
    const { client } = makeHarness(() =>
      jsonResponse(makeRunList([makeRun({ id: "xss-run", agent_name: hostile })]))
    );
    const { container } = renderRuns(client);
    await screen.findByRole("table", { name: "Runs" });
    expect(screen.getByText(hostile)).toBeVisible();
    expect(container.querySelector("img")).toBeNull();
  });
});
