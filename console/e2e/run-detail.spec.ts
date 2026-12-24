import { expect, test } from "@playwright/test";

test("run detail shows status, failure class, ordered timeline and compact tool calls", async ({
  page,
}) => {
  await page.goto("/runs/e2e-run-detail");
  await expect(page.getByRole("heading", { level: 1, name: "Run detail" })).toBeVisible();

  const summary = page.getByRole("region", { name: "Status and failure class" });
  await expect(summary).toBeVisible();
  await expect(summary.locator(".status-badge-label")).toHaveText("Succeeded");
  await expect(summary).toContainText("rag-banking-assistant");
  await expect(summary).toContainText("None");
  await expect(summary).toContainText("trace-e2e-1");

  const timeline = page.getByRole("list", { name: "Event timeline" });
  await expect(timeline).toBeVisible();
  // The mock API returns events shuffled; the timeline must be ordered by seq.
  const seqs = await timeline
    .locator(":scope > li")
    .evaluateAll((items) => items.map((item) => item.getAttribute("data-seq")));
  expect(seqs).toEqual(["1", "2", "3", "4"]);
  await expect(timeline.locator(":scope > li").first()).toContainText("run.created");
  await expect(timeline.locator(":scope > li").last()).toContainText("run.succeeded");

  const table = page.getByRole("table", { name: "Tool calls" });
  await expect(table).toBeVisible();
  await expect(table.locator("tbody tr")).toHaveCount(2);
  await expect(table.getByText("search_policy")).toBeVisible();
  await expect(table.getByText("query_sql")).toBeVisible();
  await expect(table.getByText("120 ms")).toBeVisible();
  await expect(page.getByText("RAW_TOOL_OUTPUT_SHOULD_NOT_RENDER")).toHaveCount(0);
  await expect(page.getByText("RAW_RUN_OUTPUT_NOT_SHOWN")).toHaveCount(0);
});

test("partial timeline failure keeps summary and tool calls, retry recovers", async ({ page }) => {
  await page.goto("/runs/e2e-run-partial");
  const timelineSection = page.getByRole("region", { name: "Event timeline" });
  const alert = timelineSection.getByRole("alert");
  await expect(alert).toContainText("Could not load event timeline");
  await expect(alert).toContainText("events temporarily unavailable");

  await expect(page.getByRole("region", { name: "Status and failure class" })).toBeVisible();
  await expect(page.getByRole("table", { name: "Tool calls" })).toBeVisible();
  await expect(timelineSection.getByRole("list", { name: "Event timeline" })).toHaveCount(0);

  await timelineSection.getByRole("button", { name: "Retry timeline" }).click();
  const timeline = timelineSection.getByRole("list", { name: "Event timeline" });
  await expect(timeline).toBeVisible();
  await expect(timeline.locator(":scope > li")).toHaveCount(2);
  await expect(timelineSection.getByRole("alert")).toHaveCount(0);
});

test("unknown run shows an error state and returns to the runs list", async ({ page }) => {
  await page.goto("/runs/missing-run");
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("Could not load run");
  await expect(alert).toContainText("run missing-run not found");
  await expect(alert).toContainText("run_not_found");
  await expect(page.getByRole("table", { name: "Tool calls" })).toHaveCount(0);

  await page.getByRole("link", { name: "Back to runs" }).click();
  await expect(page).toHaveURL(/\/runs$/);
  await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();
});

test("run detail is keyboard operable: tab to navigation and back to runs", async ({ page }) => {
  await page.goto("/runs/e2e-run-detail");
  await expect(page.getByRole("list", { name: "Event timeline" })).toBeVisible();

  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveText("Skip to main content");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveText("Runs");
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/runs$/);
  await expect(page.getByRole("heading", { level: 1, name: "Run list" })).toBeVisible();
});
