# load_test

| Field | Value |
|---|---|
| Milestone | M3 |
| Status | not started |
| Question | What are API p95, queue wait and end-to-end run times at 30-50 concurrent runs? |
| Design | see docs/milestones/M3-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M3 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Environment line: CPU/RAM, container limits, worker count, RPS/start pattern, warm-up, duration
- API p50/p95/p99 for GET /runs, GET /runs/{id}, POST /runs; error rate
- Queue wait p50/p95; end-to-end run time p50/p95 for the measured workload
- Raw JSON under reports/local/ and the load_test.py command; no sleep-based waits
- State explicitly whether p95 target <= 150-200 ms was met or missed

## Gate checklist (from milestone doc)

- [ ] 30-50 concurrent-run load report has p95, error rate, environment and limits
- [ ] p95 target recorded as met or missed (measured value replaces target)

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
