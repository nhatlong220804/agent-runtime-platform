import { expect, test } from "@playwright/test";

test("create diff flow: pick versions and fixture set, see pending then result, open case explanation", async ({
  page,
}) => {
  await page.goto("/diffs");
  await expect(page.getByRole("heading", { level: 1, name: "Version diffs" })).toBeVisible();

  const baseSelect = page.getByLabel("Base version");
  await expect(baseSelect.locator("option", { hasText: "1.0.0" })).toHaveCount(1);
  const fixtureSelect = page.getByLabel("Fixture set");
  await expect(fixtureSelect.locator("option", { hasText: "rag-golden-smoke" })).toHaveCount(1);

  await expect(page.getByRole("table", { name: "Recent diffs" })).toBeVisible();
  await expect(page.getByRole("link", { name: "diff-e2e-detail" })).toBeVisible();

  await baseSelect.selectOption("ver-base");
  await page.getByLabel("Candidate version").selectOption("ver-candidate");
  await fixtureSelect.selectOption("fs-smoke");
  await page.getByRole("button", { name: "Create diff" }).click();

  await expect(page).toHaveURL(/\/diffs\/diff-e2e-new$/);
  await expect(page.getByText(/Diff is queued\./)).toBeVisible();

  // The harness returns queued on the first poll and succeeded afterwards;
  // the page polls automatically, so the result appears without a reload.
  const summary = page.getByRole("region", { name: "Summary" });
  await expect(summary).toBeVisible();
  await expect(page.getByRole("region", { name: "Provenance" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Regressions" })).toContainText("fix-001");
  await expect(page.getByRole("region", { name: "Exclusions" })).toContainText(
    "candidate_timeout"
  );
  await expect(summary).toContainText("0.012500");

  const table = page.getByRole("table", { name: "Diff items" });
  await expect(table).toBeVisible();
  await expect(table.getByText("q-001")).toBeVisible();

  await table.getByRole("button", { name: "Explain q-001" }).click();
  const explanation = page.getByRole("region", { name: "Case explanation: q-001" });
  await expect(explanation).toBeVisible();
  await expect(explanation.getByRole("link", { name: "run-base-e2e" })).toHaveAttribute(
    "href",
    "/runs/run-base-e2e"
  );
  await expect(explanation.getByText("in 80 / out 20")).toBeVisible();
  await expect(explanation).toContainText("new_failure");

  await explanation.getByRole("button", { name: "Close explanation" }).click();
  await expect(explanation).toHaveCount(0);
});

test("diff list links to a failed diff error state and back", async ({ page }) => {
  await page.goto("/diffs");
  const table = page.getByRole("table", { name: "Recent diffs" });
  await expect(table).toBeVisible();
  await expect(table.locator(".status-badge-label", { hasText: "Failed" })).toBeVisible();

  await table.getByRole("link", { name: "diff-e2e-failed" }).click();
  await expect(page).toHaveURL(/\/diffs\/diff-e2e-failed$/);
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("Diff failed");
  await expect(alert).toContainText("base_run_failures");
  await expect(page.getByRole("region", { name: "Summary" })).toHaveCount(0);
  await expect(page.getByRole("table", { name: "Diff items" })).toHaveCount(0);

  await page.getByRole("link", { name: "Back to diffs" }).click();
  await expect(page).toHaveURL(/\/diffs$/);
  await expect(page.getByRole("heading", { level: 1, name: "Version diffs" })).toBeVisible();
});

test("diff detail flag filter narrows items and resets pagination", async ({ page }) => {
  await page.goto("/diffs/diff-e2e-detail");
  const table = page.getByRole("table", { name: "Diff items" });
  await expect(table).toBeVisible();
  await expect(table.locator("tbody tr")).toHaveCount(3);
  await expect(page.getByText("Showing 1–3 of 3 items")).toBeVisible();

  await page.getByLabel("Flag filter").selectOption("new_failure");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await expect(table.getByText("q-001")).toBeVisible();
  await expect(page.getByText("Showing 1–1 of 1 items")).toBeVisible();

  await page.getByLabel("Flag filter").selectOption("latency_regression");
  await expect(table.locator("tbody tr")).toHaveCount(1);
  await expect(table.getByText("q-002")).toBeVisible();

  await page.getByLabel("Flag filter").selectOption("");
  await expect(table.locator("tbody tr")).toHaveCount(3);
});
