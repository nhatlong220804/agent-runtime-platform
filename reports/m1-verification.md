# m1-verification

| Field | Value |
|---|---|
| Milestone | M1 |
| Status | not started |
| Question | Do durable, idempotent runs execute through API -> PostgreSQL -> Redis -> worker with passing tests? |
| Design | see docs/milestones/M1-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M1 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Architecture sequence diagram for create and worker completion
- API transcript: idempotent 201 vs 200, 409 conflict, 422 validation, cancel 409
- Test output summary with counts (>= 20 meaningful tests) and lint clean
- PostgreSQL 16 + Redis 7 integration command and result (real services)
- State diagram plus a real event-history sample (ordered seq)
- Explicit list of what is unverified (e.g., compose smoke if Docker absent)

## Gate checklist (from milestone doc)

- [ ] migration creates schema + indexes from empty PostgreSQL
- [ ] unit and API suites pass with lint clean
- [ ] PostgreSQL + Redis integration verified in CI
- [ ] an API-created run completes through a real worker with ordered events
- [ ] retry, timeout, cancel, idempotency conflict, terminal immutability tested
- [ ] compose smoke recorded or marked unverified locally with reason
- [ ] report records target misses; design has Spec vs reality filled
- [ ] README does not over-claim for M1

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
