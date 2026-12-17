# event_query

| Field | Value |
|---|---|
| Milestone | M3 |
| Status | not started |
| Question | What is the query plan and p95 for paginated event/history queries at 100k events? |
| Design | see docs/milestones/M3-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M3 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Seed procedure: 100,000 synthetic events with documented run/time distribution; raw path
- p50/p95 for GET /runs/{id}/events?after_seq=&limit= and GET /runs?status=&limit=&offset=
- EXPLAIN ANALYZE plan for each measured query showing index use (or recorded seq scan with reason)
- Index list with sizes; any index added because of this measurement

## Gate checklist (from milestone doc)

- [ ] 100k-event query performance and indexing are measured
- [ ] p95 < 200 ms target evaluated as met or missed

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
