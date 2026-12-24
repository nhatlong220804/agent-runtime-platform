import { expect, test } from "@playwright/test";

test("run list renders status text, links, counts and pagination", async ({ page }) => {
  const responsePromise = page.waitForResponse(
    (response) => response.url().includes("/api/runs") && response.request().method() === "GET"
  );
  await page.goto("/runs");
  const response = await responsePromise;
  expect(response.status()).toBe(200);
  expect(new URL(response.url()).searchParams.get("limit")).toBe("20");

  await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();
  await expect(page.getByText("Showing 1–20 of 25 runs")).toBeVisible();
  await expect(page.getByText("Page 1 of 2")).toBeVisible();
  await expect(page.getByRole("link", { name: "e2e-000" })).toBeVisible();

  const firstBadge = page.locator('[data-status="succeeded"]').first();
  await expect(firstBadge.locator(".status-badge-label")).toHaveText("Succeeded");
  await expect(firstBadge.locator(".status-badge-glyph")).toHaveText("✓");
  await expect(page.locator('[data-status="failed"] .status-badge-label').first()).toHaveText(
    "Failed"
  );

  await page.getByRole("button", { name: "Next page" }).click();
  await expect(page).toHaveURL(/offset=20/);
  await expect(page.getByText("Showing 21–25 of 25 runs")).toBeVisible();
  await expect(page.getByText("Page 2 of 2")).toBeVisible();
  await expect(page.getByRole("button", { name: "Next page" })).toBeDisabled();

  await page.getByRole("button", { name: "Previous page" }).click();
  await expect(page.getByText("Showing 1–20 of 25 runs")).toBeVisible();
});

test("filter form narrows runs by status, agent and trigger, then resets", async ({ page }) => {
  await page.goto("/runs");
  await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();

  await page.getByLabel("Status").selectOption("failed");
  await page.getByLabel("Agent").fill("rag-banking-assistant");
  await page.getByLabel("Trigger").selectOption("cron");
  const filteredResponse = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.pathname === "/api/runs" &&
      url.searchParams.get("status") === "failed" &&
      url.searchParams.get("agent_name") === "rag-banking-assistant" &&
      url.searchParams.get("trigger_type") === "cron" &&
      url.searchParams.get("offset") === "0"
    );
  });
  await page.getByRole("button", { name: "Apply filters" }).click();
  await filteredResponse;

  await expect(page).toHaveURL(
    "/runs?status=failed&agent=rag-banking-assistant&trigger=cron"
  );
  await expect(page.getByText("Showing 1–1 of 1 runs")).toBeVisible();
  await expect(page.getByRole("link", { name: "e2e-022" })).toBeVisible();
  await expect(page.getByRole("link", { name: "e2e-000" })).toHaveCount(0);

  await page.getByRole("button", { name: "Reset filters" }).click();
  await expect(page).toHaveURL(/\/runs$/);
  await expect(page.getByLabel("Status")).toHaveValue("");
  await expect(page.getByLabel("Agent")).toHaveValue("");
  await expect(page.getByLabel("Trigger")).toHaveValue("");
  await expect(page.getByText("Showing 1–20 of 25 runs")).toBeVisible();
});

test("empty state is distinct from loading and error states", async ({ page }) => {
  await page.goto("/runs?agent=empty-agent");
  await expect(page.getByText("No runs match these filters.")).toBeVisible();
  await expect(page.getByText("Showing 0 of 0 runs")).toBeVisible();
  await expect(page.getByRole("table", { name: "Runs" })).toHaveCount(0);
  await expect(page.getByRole("alert")).toHaveCount(0);
});

test("API error shows an alert and retry recovers", async ({ page }) => {
  await page.goto("/runs?agent=api-flaky");
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("Could not load runs");
  await expect(alert).toContainText("API is temporarily unavailable.");
  await expect(page.getByRole("table", { name: "Runs" })).toHaveCount(0);

  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByRole("table", { name: "Runs" })).toBeVisible();
  await expect(page.getByRole("alert")).toHaveCount(0);
  await expect(page.getByText("Showing 1–20 of 25 runs")).toBeVisible();
});

test("hostile run names are rendered as text, never as HTML", async ({ page }) => {
  await page.goto("/runs");
  const table = page.getByRole("table", { name: "Runs" });
  await expect(table).toBeVisible();
  await expect(table.getByText('<img src=x onerror="window.__xss=1">')).toBeVisible();
  await expect(page.locator('img[src="x"]')).toHaveCount(0);
  const injected = await page.evaluate(
    () => (window as unknown as { __xss?: number }).__xss ?? null
  );
  expect(injected).toBeNull();
});
