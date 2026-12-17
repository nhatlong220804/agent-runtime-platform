# Report Template

Copy to `reports/<name>.md` (or start from `reports/_TEMPLATE.md`). Every report answers the same
four questions in the same order (`OBSERVABILITY_AND_EVIDENCE.md`).

| Field | Value |
|---|---|
| Report | e.g. `m1-verification`, `snapshot_benchmark` |
| Milestone | M1 … M6 |
| Status | `in progress` / `complete` |
| Date | YYYY-MM-DD |
| Commit | short SHA (or `uncommitted`) |
| Environment | OS, kernel, CPU, RAM, disk/filesystem; Docker version if used; cache state (cold/warm); container limits |
| Reproduce | exact commands (or link to `scripts/...`) |
| Raw data | path under `reports/local/...` (never committed if large) |

## 1. Measured

Table: Metric | Value | Unit | Method / definition | Target | Pass? | Notes. Every number has a
reproduce command; every target that was missed is written as missed.

## 2. Worse than expected

What surprised us, what target was missed, which dependency was unavailable, which assumption did
not hold. A report with no measurements yet is `in progress`, not passed.

## 3. Decision

Accepted trade-off or changed implementation, with ADR link if one exists. If a design decision
changed, say which `Spec vs reality` row it maps to.

## 4. Next

Up to three concrete actions with owners/tasks (e.g., M3-T08).

## 5. Limitations

What this report does **not** establish. Example: "p95 measured on one laptop with 8 workers;
no claim about multi-node clusters."

## 6. Gate checklist (for milestone reports)

Copy the milestone acceptance gate here as checkboxes, each with an evidence link (`tests/…`,
command, or section of this report). A missed box is `not done: <reason>`, never silently omitted.
