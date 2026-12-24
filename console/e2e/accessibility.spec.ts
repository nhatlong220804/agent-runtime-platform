import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

async function analyze(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  const summary = results.violations.map((violation) => ({
    id: violation.id,
    impact: violation.impact,
    help: violation.help,
    nodes: violation.nodes.map((node) => node.target.join(" ")),
  }));
  expect(summary, JSON.stringify(summary, null, 2)).toEqual([]);
}

const AXE_ROUTES: Array<{ name: string; path: string; ready: string }> = [
  { name: "runs list", path: "/runs", ready: "Runs" },
  { name: "run detail", path: "/runs/e2e-run-detail", ready: "Event timeline" },
  { name: "diff list + create form", path: "/diffs", ready: "Recent diffs" },
  { name: "diff detail", path: "/diffs/diff-e2e-detail", ready: "Diff items" },
];

for (const route of AXE_ROUTES) {
  test(`axe: ${route.name} has no WCAG A/AA violations`, async ({ page }) => {
    await page.goto(route.path);
    if (route.ready === "Runs") {
      await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();
    } else if (route.ready === "Event timeline") {
      await expect(page.getByRole("list", { name: "Event timeline" })).toBeVisible();
      await expect(page.getByRole("table", { name: "Tool calls" })).toBeVisible();
    } else if (route.ready === "Recent diffs") {
      await expect(page.getByRole("table", { name: "Recent diffs" })).toBeVisible();
      await expect(page.getByLabel("Base version").locator("option", { hasText: "1.0.0" })).toHaveCount(1);
    } else {
      await expect(page.getByRole("table", { name: "Diff items" })).toBeVisible();
    }
    await analyze(page);
  });
}

test("axe: error and partial-failure states have no WCAG A/AA violations", async ({ page }) => {
  await page.goto("/runs/missing-run");
  await expect(page.getByRole("alert")).toContainText("Could not load run");
  await analyze(page);

  await page.goto("/runs/e2e-run-partial");
  const timelineSection = page.getByRole("region", { name: "Event timeline" });
  await expect(timelineSection.getByRole("alert")).toBeVisible();
  await analyze(page);

  await page.goto("/diffs/diff-e2e-failed");
  await expect(page.getByRole("alert")).toContainText("Diff failed");
  await analyze(page);
});

test("axe: dark colour scheme has no WCAG A/AA violations on runs and diff detail", async ({
  page,
}) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/runs");
  await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();
  await analyze(page);
  await page.goto("/diffs/diff-e2e-detail");
  await expect(page.getByRole("table", { name: "Diff items" })).toBeVisible();
  await analyze(page);
});

test("status is never conveyed by colour alone: every badge has text and a glyph", async ({
  page,
}) => {
  await page.goto("/runs");
  await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();
  const badges = page.locator(".status-badge");
  const count = await badges.count();
  expect(count).toBeGreaterThanOrEqual(7);
  const seen = new Set<string>();
  for (let index = 0; index < count; index += 1) {
    const badge = badges.nth(index);
    const status = await badge.getAttribute("data-status");
    expect(status).not.toBeNull();
    seen.add(status ?? "");
    await expect(badge.locator(".status-badge-label")).not.toBeEmpty();
    await expect(badge.locator(".status-badge-glyph")).not.toBeEmpty();
  }
  for (const status of ["queued", "running", "blocked", "succeeded", "failed", "timed_out", "cancelled"]) {
    expect(seen.has(status)).toBe(true);
  }
});

test("keyboard-only user can filter the runs list and activate pagination", async ({ page }) => {
  await page.goto("/runs");
  await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();

  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveText("Skip to main content");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveText("Runs");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveText("Diffs");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveText("Agent");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveAccessibleName("Status");

  await page.keyboard.press("ArrowDown");
  await expect(page.getByLabel("Status")).toHaveValue("queued");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveAccessibleName("Agent");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveAccessibleName("Trigger");
  await page.keyboard.press("Tab");
  await expect(page.locator(":focus")).toHaveAccessibleName("Apply filters");
  await page.keyboard.press("Enter");

  await expect(page).toHaveURL(/\/runs\?status=queued$/);
  await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();
  await expect(page.getByLabel("Status")).toHaveValue("queued");

  // Keyboard activation of Reset and pagination controls.
  await page.getByRole("button", { name: "Reset filters" }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/runs$/);
  await expect(page.getByText("Showing 1–20 of 25 runs")).toBeVisible();

  await page.getByRole("button", { name: "Next page" }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/offset=20/);
  await expect(page.getByText("Showing 21–25 of 25 runs")).toBeVisible();
});

test("keyboard focus order on the diffs page follows the visual flow", async ({ page }) => {
  await page.goto("/diffs");
  await expect(page.getByRole("table", { name: "Recent diffs" })).toBeVisible();
  await expect(page.getByLabel("Base version").locator("option", { hasText: "1.0.0" })).toHaveCount(1);

  const expectedFocus = [
    "Skip to main content",
    "Runs",
    "Diffs",
    "Agent",
    "Agent name",
    "Load versions",
    "Base version",
    "Candidate version",
    "Fixture set",
    "Concurrency",
    "Create diff",
  ];
  for (const name of expectedFocus) {
    await page.keyboard.press("Tab");
    await expect(page.locator(":focus")).toHaveAccessibleName(name);
  }
});

test("diff detail explanation and retry states are keyboard operable", async ({ page }) => {
  await page.goto("/diffs/diff-e2e-detail");
  const table = page.getByRole("table", { name: "Diff items" });
  await expect(table).toBeVisible();

  await page.getByRole("button", { name: "Explain q-001" }).focus();
  await page.keyboard.press("Enter");
  const explanation = page.getByRole("region", { name: "Case explanation: q-001" });
  await expect(explanation).toBeVisible();
  await explanation.getByRole("button", { name: "Close explanation" }).focus();
  await page.keyboard.press("Enter");
  await expect(explanation).toHaveCount(0);

  await page.goto("/runs/e2e-run-partial");
  const retry = page.getByRole("button", { name: "Retry timeline" });
  await expect(retry).toBeVisible();
  await retry.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("list", { name: "Event timeline" })).toBeVisible();
});
