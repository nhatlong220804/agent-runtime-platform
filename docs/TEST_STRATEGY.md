# Test Strategy

## Test layers

| Layer | Dependencies | Purpose | Required gate |
|---|---|---|---|
| Unit | none outside Python | state transitions, validation, retry decisions, serialization | every PR |
| API contract | in-memory repository and recording queue | HTTP status, schemas, idempotency, pagination, errors | every PR |
| Database integration | real PostgreSQL | constraints, guarded updates, concurrent submission, persistence | integration CI |
| Queue integration | real Redis + RQ worker | enqueue/dequeue, worker execution, job identity | integration CI |
| Compose smoke | API, worker, PostgreSQL, Redis | clean startup, health, one end-to-end run | M1/M6 |
| Load/recovery | real stack | p95, throughput, worker-kill behavior, recovery | M3 report |
| Sandbox/security | real Docker runner | isolation controls, filesystem/workspace integrity | M2 report |
| Browser | API + console | run list, timeline, diff, accessibility basics | M5 report |

Mocks test orchestration assumptions. They do not substitute for the integration layer required
by the milestone.

## M1 critical scenarios

### Run creation and idempotency

- create a valid run and return `201`;
- return the original run with `200` for an identical key and payload;
- reject the same key with different input using `409`;
- tolerate competing create calls without duplicate authoritative runs;
- bound input size, page size, timeout, and attempts;
- do not expose internal exception details in API errors.

### State machine

- only documented transitions are legal;
- a queued run can start once; a terminal run cannot be restarted;
- queued/running work can be cancelled according to the contract;
- cancellation of a terminal run returns `409`;
- terminal transition writes completion fields and an event exactly once.

### Retry and timeout

- transient failure before the attempt limit queues a retry with deterministic backoff;
- final transient failure records the error class and terminal failure;
- a runner exceeding its deadline becomes timed out, not generic failed;
- old/stale execution attempts cannot overwrite a newer terminal state;
- queue retry and worker crash are tested separately.

### Query and events

- list filters, stable ordering, and page limits work;
- unknown UUID returns `404` with stable error code;
- run events are ordered by sequence and bounded;
- queue outage returns `503 queue_unavailable` without creating a run that looks dispatchable.

## Benchmark rigor

Correctness checks run before timing. Every harness supports a small smoke dataset and a full
report dataset. The full dataset is generated deterministically and is not committed. Raw results
are JSON/CSV; the Markdown report is generated or directly traceable to those results.

## Integrity rules

- Never edit raw measurements to improve a result.
- Never remove slow outliers without recording why.
- A skipped integration test is evidence of missing verification, not a pass.
- A target miss stays in the report with a proposed decision, even when the implementation works.
- The current local environment cannot run Docker; document Compose status accordingly.
