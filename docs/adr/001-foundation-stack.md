# ADR 001 — PostgreSQL Run State and Redis/RQ Dispatch

| Field | Value |
|---|---|
| Status | accepted |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/001-runtime.md |

## Context

The first milestone requires a durable, queryable run lifecycle plus asynchronous execution.
The project needs actual relational and concurrency evidence for a backend platform role without
introducing orchestration more complex than the problem.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Redis queue is both state and queue | one dependency, simple demo | weak fit for indexed lifecycle history, durable transitions, and audit | state must survive independently of dispatch |
| Synchronous API worker | no queue required | API request lifetime tied to agent time; no recovery path | contradicts platform trigger model |
| Celery | mature scheduling/retry ecosystem | more config/concepts than one worker slice requires | lifecycle semantics should remain explicit in M1 |
| RQ + PostgreSQL | small queue API, relational history, direct integration evidence | Redis outage/reconciliation must be handled explicitly | chosen |

## Decision

Use PostgreSQL/SQLAlchemy/Alembic for authoritative runs and events, and Redis/RQ only to carry
run UUIDs. The service layer owns idempotency and guarded state changes; RQ does not own business
status. Implement in-memory adapters for deterministic tests and a real integration suite for
PostgreSQL/Redis; do not treat SQLite tests as database-concurrency proof.

## Consequences

- Positive: durable queryable history, explicit state transitions, small queue surface.
- Positive: different queue implementations can be evaluated later without changing API semantics.
- Negative: post-commit enqueue failure creates a real reconciliation requirement.
- Negative: background work is at-least-once unless an individual effect adds stronger guarantees.
- Harder later: heartbeat ownership and scheduler overlap need fencing/reconciliation in M3.

## Revisit trigger

Revisit RQ if measured queue/recovery behavior cannot support the M3 load/failure matrix with
operable reconciliation, or if durable delayed jobs become a demonstrated bottleneck. Revisit the
repository transaction design if real side effects are added without a worker fencing model.

## Spec vs reality

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| PostgreSQL is authoritative; Redis/RQ carries run UUIDs only and does not own business status | Implemented: service layer owns idempotency/transitions; RQ job payload is run id; reconciler/reaper recover lost dispatch (M3 chaos: Redis restart re-enqueued 4 lost jobs once) | No change; confirmed by M1/M3 tests and `reports/chaos.md` | 001 |
| In-memory adapters for deterministic tests plus real PostgreSQL/Redis integration suite; SQLite is not concurrency proof | Implemented: local unit/API run on memory adapters, 86 integration tests use PostgreSQL 16/Redis 7; SQLite not used as concurrency evidence | No change; `reports/m1-verification.md`, CI `integration` job | 001 |
| Post-commit enqueue failure is a real reconciliation requirement; background work is at-least-once | Confirmed in M3 (`queue_unavailable` leaves durable queued run; reconciler re-enqueues after 30 s age); side effects remain at-least-once | Kept as accepted limitation; reconciliation added in M3 | 001 |
