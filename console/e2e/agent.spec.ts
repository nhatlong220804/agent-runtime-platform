import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("agent page submits a prompt, shows the live structured trace and final answer", async ({
  page,
}) => {
  await page.goto("/agent");
  await expect(page.getByRole("heading", { level: 1, name: "Agent" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Agent" })).toHaveAttribute("href", "/agent");

  await page.getByLabel("Prompt").fill("What is the late fee?");
  await page.getByRole("button", { name: "Run agent" }).click();

  await expect(page.getByTestId("final-answer")).toContainText(
    "A 5% late payment fee applies after the due date"
  );
  const trace = page.getByRole("list", { name: "Agent trace events" });
  await expect(trace).toBeVisible();
  await expect(trace).toContainText("agent.model_call · step 1");
  await expect(trace).toContainText("tool.requested · search_policy");
  await expect(trace).toContainText('{"query": "late fee"}');
  await expect(trace).toContainText("tool.result · search_policy");
  await expect(trace).toContainText("allow (rule-1)");
  await expect(trace).toContainText("POL-001");
  await expect(trace).toContainText("agent.answer · step 2");

  const seqs = await trace
    .locator(":scope > li")
    .evaluateAll((items) => items.map((item) => item.getAttribute("data-event-type")));
  expect(seqs[0]).toBe("run.created");
  expect(seqs[seqs.length - 1]).toBe("run.succeeded");
  expect(seqs.indexOf("agent.model_response")).toBeLessThan(seqs.indexOf("tool.requested"));
  expect(seqs.indexOf("tool.requested")).toBeLessThan(seqs.indexOf("tool.result"));
  expect(seqs.indexOf("tool.result")).toBeLessThan(seqs.indexOf("agent.answer"));

  await expect(page.getByText("gpt-6.2-sol").first()).toBeVisible();
  await expect(page.getByRole("link", { name: /agent-e2e-/ })).toHaveAttribute("href", /\/runs\/agent-e2e-/);
});

test("agent page does not render model or tool text as HTML", async ({ page }) => {
  await page.goto("/agent");
  await page.getByRole("button", { name: "Use example prompt" }).click();
  await expect(page.getByLabel("Prompt")).toHaveValue(/late payment fee/);
  await page.getByRole("button", { name: "Run agent" }).click();
  await expect(page.getByTestId("final-answer")).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined();
});

test("axe: agent page with a completed trace has no WCAG A/AA violations", async ({ page }) => {
  await page.goto("/agent");
  await page.getByLabel("Prompt").fill("What is the late fee?");
  await page.getByRole("button", { name: "Run agent" }).click();
  await expect(page.getByTestId("final-answer")).toBeVisible();
  await expect(page.getByRole("list", { name: "Agent trace events" })).toBeVisible();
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
});
