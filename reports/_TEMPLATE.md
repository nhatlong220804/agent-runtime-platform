# <Report name>

| Field | Value |
|---|---|
| Report | e.g. `m1-verification`, `snapshot_benchmark` |
| Milestone | M1 … M6 |
| Status | `in progress` / `complete` |
| Date | YYYY-MM-DD |
| Commit | short SHA (or `uncommitted`) |
| Environment | OS, kernel, CPU, RAM, disk/filesystem; Docker version if used; cache state (cold/warm); container limits |
| Reproduce | exact commands (or link to `scripts/...`) |
| Raw data | path under `reports/local/...` |

## 1. Measured

| Metric | Value | Unit | Method / definition | Target | Pass? | Notes |
|---|---|---|---|---|---|---|
| | | | | | | |

Every number has a reproduce command; every missed target is written as missed.

## 2. Worse than expected

What surprised us, what target was missed, which dependency was unavailable, which assumption did
not hold.

## 3. Decision

Accepted trade-off or changed implementation, with ADR link if one exists.

## 4. Next

Up to three concrete actions with task ids.

## 5. Limitations

What this report does **not** establish.

## 6. Gate checklist

- [ ] each item with evidence link
- [ ] a missed item is `not done: <reason>`, never omitted
