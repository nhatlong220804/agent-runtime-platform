import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ApiContext } from "../api/ApiContext";
import { ApiClient } from "../api/client";
import type { DiffJobOut } from "../api/types";
import {
  failedDiffJob,
  makeDiffItem,
  queuedDiffJob,
  sampleDiffItems,
  sampleDiffJob,
} from "../fixtures/diffs";
import { DiffDetailPage } from "./DiffDetailPage";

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

function renderDetail(client: ApiClient, diffId: string) {
  return render(
    <ApiContext.Provider value={client}>
      <MemoryRouter initialEntries={[`/diffs/${diffId}`]}>
        <Routes>
          <Route path="/diffs/:diffId" element={<DiffDetailPage />} />
          <Route path="/diffs" element={<h1>Diffs list route</h1>} />
          <Route path="/runs/:runId" element={<h1>Run detail route</h1>} />
        </Routes>
      </MemoryRouter>
    </ApiContext.Provider>
  );
}

interface DetailHandlers {
  job?: (url: URL) => Response | Promise<Response>;
  items?: (url: URL) => Response | Promise<Response>;
  item?: (url: URL) => Response | Promise<Response>;
}

function detailHandler(
  job: DiffJobOut,
  overrides: DetailHandlers = {}
): Handler {
  return (url) => {
    if (url.pathname.endsWith("/items")) {
      if (overrides.items) {
        return overrides.items(url);
      }
      const offset = Number(url.searchParams.get("offset") ?? "0");
      return jsonResponse({
        items: offset === 0 ? sampleDiffItems : [],
        limit: 20,
        offset,
        count: offset === 0 ? sampleDiffItems.length : sampleDiffItems.length,
      });
    }
    if (url.pathname.includes("/items/")) {
      if (overrides.item) {
        return overrides.item(url);
      }
      const ref = decodeURIComponent(url.pathname.split("/").at(-1) ?? "");
      const found = sampleDiffItems.find(
        (item) => item.fixture_id === ref || item.fixture_name === ref
      );
      if (!found) {
        return jsonResponse(
          { error: { code: "diff_item_not_found", message: "item missing" } },
          404
        );
      }
      return jsonResponse(found);
    }
    if (overrides.job) {
      return overrides.job(url);
    }
    return jsonResponse(job);
  };
}

describe("DiffDetailPage", () => {
  it("renders provenance, summary, lists, items and opens per-case explanation", async () => {
    const { client, calls } = makeHarness(detailHandler(sampleDiffJob));
    const user = userEvent.setup();
    renderDetail(client, "diff-succeeded");

    const provenance = await screen.findByRole("region", { name: "Provenance" });
    expect(screen.getByRole("heading", { level: 1, name: "Diff detail" })).toBeVisible();
    const headerStatus = screen.getByText("Succeeded", { selector: ".status-badge-label" });
    expect(headerStatus).toBeVisible();
    expect(screen.getByRole("link", { name: "Back to diffs" })).toHaveAttribute("href", "/diffs");
    expect(provenance).toHaveTextContent("Base config hash");
    expect(provenance).toHaveTextContent("a".repeat(64));
    expect(provenance).toHaveTextContent("b".repeat(64));
    expect(provenance).toHaveTextContent("c".repeat(64));
    expect(provenance).toHaveTextContent("Latency threshold");
    expect(provenance).toHaveTextContent("50 ms");
    expect(provenance).toHaveTextContent("20%");
    expect(provenance).toHaveTextContent("sandbox");
    expect(provenance).toHaveTextContent("No");
    expect(provenance).toHaveTextContent("4");

    const summary = screen.getByRole("region", { name: "Summary" });
    expect(within(summary).getByText("Compared").parentElement).toHaveTextContent("3");
    expect(within(summary).getByText("Cost delta sum").parentElement).toHaveTextContent(
      "0.012500"
    );
    expect(within(summary).getByText("Tokens in sum").parentElement).toHaveTextContent("120");
    expect(within(summary).getByText("Deadline reached").parentElement).toHaveTextContent("No");

    const regressions = screen.getByRole("region", { name: "Regressions" });
    expect(within(regressions).getByText("fix-001")).toBeVisible();
    expect(within(regressions).getAllByText("outcome_changed").length).toBeGreaterThan(0);
    expect(within(regressions).getByText("fix-002")).toBeVisible();
    expect(within(regressions).getAllByText("latency_regression").length).toBeGreaterThan(0);
    const fixed = screen.getByRole("region", { name: "Fixed failures" });
    expect(within(fixed).getByText("fix-003")).toBeVisible();
    const exclusions = screen.getByRole("region", { name: "Exclusions" });
    expect(within(exclusions).getByText("fix-004")).toBeVisible();
    expect(within(exclusions).getByText("candidate_timeout")).toBeVisible();

    const table = await screen.findByRole("table", { name: "Diff items" });
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(within(table).getByText("q-001")).toBeVisible();
    expect(within(table).getByText("0.100000")).toBeVisible();

    await user.click(within(table).getByRole("button", { name: "Explain q-001" }));
    const explanation = await screen.findByRole("region", {
      name: "Case explanation: q-001",
    });
    expect(within(explanation).getByRole("link", { name: "run-base-1" })).toHaveAttribute(
      "href",
      "/runs/run-base-1"
    );
    expect(within(explanation).getByRole("link", { name: "run-cand-1" })).toHaveAttribute(
      "href",
      "/runs/run-cand-1"
    );
    expect(within(explanation).getByText("in 80 / out 20")).toBeVisible();
    expect(within(explanation).getAllByText("new_failure").length).toBeGreaterThan(0);

    const itemCall = calls.find((call) => call.url.pathname.includes("/items/"));
    expect(itemCall?.url.pathname).toBe("/diffs/diff-succeeded/items/fix-001");

    await user.click(within(explanation).getByRole("button", { name: "Close explanation" }));
    expect(
      screen.queryByRole("region", { name: "Case explanation: q-001" })
    ).not.toBeInTheDocument();
  });

  it("shows queued pending state and refreshes to the completed diff", async () => {
    let jobCalls = 0;
    const { client } = makeHarness(
      detailHandler(queuedDiffJob, {
        job: () => {
          jobCalls += 1;
          return jsonResponse(jobCalls === 1 ? queuedDiffJob : { ...sampleDiffJob, id: "diff-queued", status: "succeeded" });
        },
      })
    );
    const user = userEvent.setup();
    renderDetail(client, "diff-queued");

    const pendingText = await screen.findByText(/Diff is queued\./);
    expect(pendingText).toBeVisible();
    expect(screen.getByRole("button", { name: "Refresh status" })).toBeVisible();
    expect(screen.queryByRole("region", { name: "Summary" })).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Diff items" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Refresh status" }));
    const summary = await screen.findByRole("region", { name: "Summary" });
    expect(summary).toBeVisible();
    expect(await screen.findByRole("table", { name: "Diff items" })).toBeVisible();
    expect(jobCalls).toBeGreaterThanOrEqual(2);
  });

  it("shows a failed diff error code without summary or items", async () => {
    const { client } = makeHarness(detailHandler(failedDiffJob));
    renderDetail(client, "diff-failed");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Diff failed");
    expect(alert).toHaveTextContent("base_run_failures");
    expect(screen.queryByRole("region", { name: "Summary" })).not.toBeInTheDocument();
    expect(screen.queryByRole("table", { name: "Diff items" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Back to diffs" })).toHaveAttribute("href", "/diffs");
  });

  it("shows the diff load error state with retry", async () => {
    let attempts = 0;
    const { client } = makeHarness(
      detailHandler(sampleDiffJob, {
        job: () => {
          attempts += 1;
          if (attempts === 1) {
            return jsonResponse(
              { error: { code: "diff_not_found", message: "diff missing" } },
              404
            );
          }
          return jsonResponse(sampleDiffJob);
        },
      })
    );
    const user = userEvent.setup();
    renderDetail(client, "missing");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load diff");
    expect(alert).toHaveTextContent("diff missing");
    expect(alert).toHaveTextContent("diff_not_found");

    await user.click(within(alert).getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("region", { name: "Summary" })).toBeVisible();
  });

  it("filters by flag and paginates items with query parameters", async () => {
    const { client, calls } = makeHarness(
      detailHandler(sampleDiffJob, {
        items: (url) => {
          const flag = url.searchParams.get("flag");
          const offset = Number(url.searchParams.get("offset") ?? "0");
          if (flag === "new_failure") {
            return jsonResponse({
              items: [sampleDiffItems[0]],
              limit: 20,
              offset: 0,
              count: 1,
            });
          }
          return jsonResponse({
            items: [makeDiffItem({ id: `item-page-${offset}`, fixture_name: `q-page-${offset}` })],
            limit: 20,
            offset,
            count: 25,
          });
        },
      })
    );
    const user = userEvent.setup();
    renderDetail(client, "diff-succeeded");

    let table = await screen.findByRole("table", { name: "Diff items" });
    expect(within(table).getByText("q-page-0")).toBeVisible();
    expect(screen.getByText("Showing 1–1 of 25 items")).toBeVisible();
    expect(screen.getByText("Page 1 of 2")).toBeVisible();
    const firstItemsCall = calls.find((call) => call.url.pathname.endsWith("/items"));
    expect(firstItemsCall?.url.searchParams.get("limit")).toBe("20");
    expect(firstItemsCall?.url.searchParams.get("offset")).toBe("0");
    expect(firstItemsCall?.url.searchParams.has("flag")).toBe(false);

    await user.click(screen.getByRole("button", { name: "Next page" }));
    await screen.findByText("q-page-20");
    expect(calls.at(-1)?.url.searchParams.get("offset")).toBe("20");
    expect(screen.getByText("Showing 21–21 of 25 items")).toBeVisible();

    await user.selectOptions(screen.getByLabelText("Flag filter"), "new_failure");
    table = await screen.findByRole("table", { name: "Diff items" });
    expect(within(table).getByText("q-001")).toBeVisible();
    const flaggedCall = calls.at(-1)!;
    expect(flaggedCall.url.searchParams.get("flag")).toBe("new_failure");
    expect(flaggedCall.url.searchParams.get("offset")).toBe("0");
    expect(screen.getByText("Showing 1–1 of 1 items")).toBeVisible();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
  });

  it("shows null summary values as an em dash instead of zero", async () => {
    const nullSummaryJob: DiffJobOut = {
      ...sampleDiffJob,
      id: "diff-null-summary",
      summary: {
        ...sampleDiffJob.summary,
        cost_delta_sum: null,
        tokens_in_sum: null,
        tokens_out_sum: null,
        unknown_cost_n: 1,
        unknown_tokens_n: 1,
      },
    };
    const { client } = makeHarness(detailHandler(nullSummaryJob));
    renderDetail(client, "diff-null-summary");
    const summary = await screen.findByRole("region", { name: "Summary" });
    expect(within(summary).getByText("Cost delta sum").parentElement).toHaveTextContent("—");
    expect(within(summary).getByText("Tokens in sum").parentElement).toHaveTextContent("—");
    expect(within(summary).getByText("Unknown cost").parentElement).toHaveTextContent("1");
  });

  it("keeps the job visible when items fail, and retries items", async () => {
    let itemAttempts = 0;
    const { client } = makeHarness(
      detailHandler(sampleDiffJob, {
        items: () => {
          itemAttempts += 1;
          if (itemAttempts === 1) {
            return jsonResponse(
              { error: { code: "internal_error", message: "items unavailable" } },
              500
            );
          }
          return jsonResponse({
            items: sampleDiffItems,
            limit: 20,
            offset: 0,
            count: sampleDiffItems.length,
          });
        },
      })
    );
    const user = userEvent.setup();
    renderDetail(client, "diff-succeeded");

    expect(await screen.findByRole("region", { name: "Summary" })).toBeVisible();
    const itemsSection = screen.getByRole("region", { name: "Diff items" });
    const alert = await within(itemsSection).findByRole("alert");
    expect(alert).toHaveTextContent("Could not load diff items");
    expect(alert).toHaveTextContent("items unavailable");

    await user.click(within(alert).getByRole("button", { name: "Retry items" }));
    const table = await screen.findByRole("table", { name: "Diff items" });
    expect(within(table).getByText("q-001")).toBeVisible();
    expect(within(itemsSection).queryByRole("alert")).not.toBeInTheDocument();
  });
});
