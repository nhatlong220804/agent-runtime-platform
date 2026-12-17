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
