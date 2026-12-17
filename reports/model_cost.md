# model_cost

| Field | Value |
|---|---|
| Milestone | M4 |
| Status | not started |
| Question | Are per-run budgets pre-checked, post-accounted, versioned and honest about unknown? |
| Design | see docs/milestones/M4-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M4 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Per-run token/cost table with pricing_version and how cost is computed; distinguish deterministic fake vs real provider
- Pre-call budget check, output token cap, post-call accounting, overruns counter behaviour
- Rows where provider usage is absent: tokens_unknown=true, cost null (never zero)
- Budget-exceeded outcome tests (before/after) and rate-limit behaviour

## Gate checklist (from milestone doc)

- [ ] token/cost quotas and reporting demonstrated with a local/mock model or measured API
- [ ] unknown accounting labelled honestly; pricing version recorded

## Measured

_not started_

## Worse than expected

_not started_

## Decision

_not started_

## Next

_not started_

## Limitations

This report does not establish anything until it is complete.
