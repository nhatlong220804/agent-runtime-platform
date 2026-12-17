# chaos

| Field | Value |
|---|---|
| Milestone | M3 |
| Status | not started |
| Question | How long is recovery after worker kill; do zombie/Redis/duplicate-scheduler cases behave as designed? |
| Design | see docs/milestones/M3-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M3 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Worker kill mid-run: raw timeline (kill epoch -> reaper requeue epoch -> next attempt -> terminal); detection/recovery times
- Zombie worker immunity: an old attempt's terminal write affects 0 rows and emits no event
- Redis restart with queued/running work: no lost run; reconciliation re-enqueues durable queued runs
- Two scheduler instances on same due schedule: one run per slot (advisory lock + trigger_key)
- Database outage/readiness: /health/ready false, typed 503, no local fallback
- Poison run: repeated recoveries stop at max_attempts with terminal failed

## Gate checklist (from milestone doc)

- [ ] worker-kill recovery demonstrated with attempt fencing and raw timings
- [ ] Redis restart and duplicate scheduler behaviour documented
- [ ] M1/M2 regressions remain green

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
