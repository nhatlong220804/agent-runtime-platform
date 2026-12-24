import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { describe, expect, it } from "vitest";

import { ApiContext } from "../api/ApiContext";
import { ApiClient } from "../api/client";
import {
  failedDiffJob,
  sampleDiffJob,
  sampleFixtureSets,
  sampleVersions,
} from "../fixtures/diffs";
import { DiffsPage } from "./DiffsPage";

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

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location">{`${location.pathname}${location.search}`}</div>;
}

function renderDiffs(client: ApiClient, initialEntry = "/diffs") {
  return render(
    <ApiContext.Provider value={client}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route
            path="/diffs"
            element={
              <>
                <DiffsPage />
                <LocationProbe />
              </>
            }
          />
          <Route
            path="/diffs/:diffId"
            element={
              <>
                <h1>Diff detail route</h1>
                <LocationProbe />
              </>
            }
          />
        </Routes>
      </MemoryRouter>
    </ApiContext.Provider>
  );
}

interface Handlers {
  versions?: Handler;
  fixtureSets?: Handler;
  diffs?: Handler;
  createDiff?: Handler;
}

function makeHandler(overrides: Handlers = {}): Handler {
  return (url, init) => {
    if (url.pathname.endsWith("/versions")) {
      if (overrides.versions) {
        return overrides.versions(url, init);
      }
      return jsonResponse({ items: sampleVersions, count: sampleVersions.length });
    }
    if (url.pathname === "/fixture-sets") {
      if (overrides.fixtureSets) {
        return overrides.fixtureSets(url, init);
      }
      return jsonResponse({ items: sampleFixtureSets, count: sampleFixtureSets.length });
    }
    if (url.pathname === "/diffs" && init?.method === "POST") {
      if (overrides.createDiff) {
        return overrides.createDiff(url, init);
      }
      return jsonResponse({ diff_id: "diff-created", status: "queued" }, 202);
    }
    if (url.pathname === "/diffs") {
      if (overrides.diffs) {
        return overrides.diffs(url, init);
      }
      return jsonResponse({
        items: [sampleDiffJob, failedDiffJob],
        count: 2,
      });
    }
    return jsonResponse({ error: { code: "not_found", message: "Unknown endpoint" } }, 404);
  };
}

describe("DiffsPage", () => {
  it("loads versions, fixture sets and existing diffs, then creates and navigates to a diff", async () => {
    const { client, calls } = makeHarness(makeHandler());
    const user = userEvent.setup();
    renderDiffs(client);

    const table = await screen.findByRole("table", { name: "Recent diffs" });
    expect(within(table).getByRole("link", { name: "diff-succeeded" })).toHaveAttribute(
      "href",
      "/diffs/diff-succeeded"
    );
    expect(within(table).getByText("Succeeded", { selector: ".status-badge-label" })).toBeVisible();
    expect(within(table).getByText("Failed", { selector: ".status-badge-label" })).toBeVisible();
    expect(within(table).getByText("base_run_failures")).toBeVisible();

    const baseSelect = await screen.findByLabelText("Base version");
    await within(baseSelect).findByRole("option", { name: /1\.0\.0/ });
    const candidateSelect = screen.getByLabelText("Candidate version");
    const fixtureSelect = screen.getByLabelText("Fixture set");
    expect(
      await within(fixtureSelect).findByRole("option", { name: /rag-golden-smoke/ })
    ).toBeInTheDocument();

    await user.selectOptions(baseSelect, "ver-base");
    await user.selectOptions(candidateSelect, "ver-candidate");
    await user.selectOptions(fixtureSelect, "fs-smoke");
    const concurrency = screen.getByLabelText("Concurrency");
    await user.clear(concurrency);
    await user.type(concurrency, "2");
    await user.click(screen.getByRole("button", { name: "Create diff" }));

    expect(await screen.findByRole("heading", { name: "Diff detail route" })).toBeVisible();
    expect(screen.getByTestId("location")).toHaveTextContent("/diffs/diff-created");
    const post = calls.find((call) => call.init?.method === "POST");
    expect(post?.url.pathname).toBe("/diffs");
    expect(JSON.parse(String(post?.init?.body))).toEqual({
      base_version_id: "ver-base",
      candidate_version_id: "ver-candidate",
      fixture_set_id: "fs-smoke",
      settings: { concurrency: 2 },
    });
  });

  it("rejects identical base and candidate versions without calling the API", async () => {
    const { client, calls } = makeHarness(makeHandler());
    const user = userEvent.setup();
    renderDiffs(client);

    const baseSelect = await screen.findByLabelText("Base version");
    await within(baseSelect).findByRole("option", { name: /1\.0\.0/ });
    await user.selectOptions(baseSelect, "ver-base");
    await user.selectOptions(screen.getByLabelText("Candidate version"), "ver-base");
    await user.selectOptions(screen.getByLabelText("Fixture set"), "fs-smoke");
    await user.click(screen.getByRole("button", { name: "Create diff" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Base and candidate versions must be different.");
    expect(calls.some((call) => call.init?.method === "POST")).toBe(false);
    expect(screen.getByTestId("location")).toHaveTextContent("/diffs");
  });

  it("shows a create error with API code and message", async () => {
    const { client } = makeHarness(
      makeHandler({
        createDiff: () =>
          jsonResponse(
            { error: { code: "base_version_not_found", message: "base version missing" } },
            404
          ),
      })
    );
    const user = userEvent.setup();
    renderDiffs(client);

    const baseSelect = await screen.findByLabelText("Base version");
    await within(baseSelect).findByRole("option", { name: /1\.0\.0/ });
    await user.selectOptions(baseSelect, "ver-base");
    await user.selectOptions(screen.getByLabelText("Candidate version"), "ver-candidate");
    await user.selectOptions(screen.getByLabelText("Fixture set"), "fs-smoke");
    await user.click(screen.getByRole("button", { name: "Create diff" }));

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not create diff");
    expect(alert).toHaveTextContent("base version missing");
    expect(alert).toHaveTextContent("base_version_not_found");
    expect(screen.getByTestId("location")).toHaveTextContent("/diffs");
  });

  it("retries a failed versions load and shows empty states for no diffs", async () => {
    let attempts = 0;
    const { client, calls } = makeHarness(
      makeHandler({
        versions: (url) => {
          attempts += 1;
          expect(url.pathname).toBe("/agents/rag-banking-assistant/versions");
          if (attempts === 1) {
            return jsonResponse(
              { error: { code: "server_error", message: "versions unavailable" } },
              500
            );
          }
          return jsonResponse({ items: sampleVersions, count: sampleVersions.length });
        },
        diffs: () => jsonResponse({ items: [], count: 0 }),
      })
    );
    const user = userEvent.setup();
    renderDiffs(client);

    const versionsSection = screen.getByRole("region", { name: "Available versions" });
    const alert = await within(versionsSection).findByRole("alert");
    expect(alert).toHaveTextContent("Could not load versions");
    expect(alert).toHaveTextContent("versions unavailable");
    expect(await screen.findByText("No diffs yet. Pick two versions and a fixture set to start a comparison.")).toBeVisible();

    await user.click(within(versionsSection).getByRole("button", { name: "Retry versions" }));
    const baseSelect = await screen.findByLabelText("Base version");
    expect(await within(baseSelect).findByRole("option", { name: /1\.0\.0/ })).toBeInTheDocument();
    expect(calls.filter((call) => call.url.pathname.endsWith("/versions"))).toHaveLength(2);
  });

  it("shows a fixture-sets error with retry", async () => {
    let attempts = 0;
    const { client } = makeHarness(
      makeHandler({
        fixtureSets: () => {
          attempts += 1;
          if (attempts === 1) {
            return jsonResponse(
              { error: { code: "fixtures_unavailable", message: "fixture sets unavailable" } },
              503
            );
          }
          return jsonResponse({ items: sampleFixtureSets, count: sampleFixtureSets.length });
        },
      })
    );
    const user = userEvent.setup();
    renderDiffs(client);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("Could not load fixture sets");
    await user.click(screen.getByRole("button", { name: "Retry fixture sets" }));
    const fixtureSelect = await screen.findByLabelText("Fixture set");
    expect(
      await within(fixtureSelect).findByRole("option", { name: /rag-golden-smoke/ })
    ).toBeInTheDocument();
  });
});
