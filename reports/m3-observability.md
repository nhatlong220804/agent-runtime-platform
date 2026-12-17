# m3-observability

| Field | Value |
|---|---|
| Milestone | M3 |
| Status | not started |
| Question | Do traces per attempt, low-cardinality metrics and JSON logs correlate correctly? |
| Design | see docs/milestones/M3-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M3 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- One trace export / span tree per attempt: span names, parent links, run_id/attempt attributes, queued-work context link
- Metrics list with labels and scrape sample; forbidden labels (run_id, attempt) absent; cardinality line count bound
- Event taxonomy mapping: every transition emits the expected event type; terminal event one per attempt
- JSON log sample with run_id/attempt/component and redaction evidence (no secrets/PII)

## Gate checklist (from milestone doc)

- [ ] structured logs/traces/metrics connected without secret leakage or label explosion
- [ ] SSE reconnect replays by seq without skips/duplicates; SSE is not source of truth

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
