import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StatusBadge } from "./StatusBadge";

describe("StatusBadge", () => {
  it.each([
    ["queued", "Queued", "…", "neutral"],
    ["running", "Running", "▶", "info"],
    ["blocked", "Blocked", "⏸", "warning"],
    ["succeeded", "Succeeded", "✓", "success"],
    ["failed", "Failed", "✕", "danger"],
    ["timed_out", "Timed out", "⏱", "danger"],
    ["cancelled", "Cancelled", "⊘", "muted"],
  ])("renders %s with a text label and non-colour glyph", (status, label, glyph, tone) => {
    const { container } = render(<StatusBadge status={status} />);
    const badge = screen.getByText(label, { selector: ".status-badge-label" });
    expect(badge).toBeVisible();
    const badgeRoot = container.querySelector(".status-badge");
    expect(badgeRoot).not.toBeNull();
    expect(badgeRoot).toHaveAttribute("data-status", status);
    expect(badgeRoot).toHaveClass(`status-badge--${tone}`);
    expect(badgeRoot?.textContent).toContain(label);
    expect(badgeRoot?.textContent).toContain(glyph);
    expect(container.querySelector(".status-badge-glyph")).toHaveAttribute(
      "aria-hidden",
      "true"
    );
  });

  it("renders an unknown status verbatim with a neutral tone", () => {
    const { container } = render(<StatusBadge status="mystery-state" />);
    expect(screen.getByText("mystery-state", { selector: ".status-badge-label" })).toBeVisible();
    expect(container.querySelector(".status-badge")).toHaveClass("status-badge--neutral");
    expect(container.querySelector(".status-badge")).toHaveAttribute(
      "data-status",
      "mystery-state"
    );
  });
});
