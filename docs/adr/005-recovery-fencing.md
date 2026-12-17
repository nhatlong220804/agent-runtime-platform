# ADR 005 — Lease Token Fencing for Worker Recovery

| Field | Value |
|---|---|
| Status | proposed (accepted at M3 start; not implemented) |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/003-scheduler-observability-recovery.md |

## Context

M1 detects a stale running row by timestamp but does not yet let a second worker safely take
over. M3 must prove that a killed worker cannot turn an unfinished run into a false success and
that an old attempt cannot write after a newer attempt owns the run. Heartbeats are the liveness
signal, but a stale timestamp alone cannot stop the old process from writing a terminal state
when it wakes up.

The NVIDIA JD lists concurrency and recovery as review themes. "Kill worker mid-run, measure
recovery" is an explicit target.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Stale timestamp only (M1 primitive) | simple | zombie worker can still write terminal state; two terminal writers possible | rejected |
| `row_version` on every write (already in M1) | prevents lost updates | a recovered attempt that keeps the same row_version counter can still pass a guarded update if the new attempt has not written yet | insufficient alone; kept as secondary guard |
| Per-attempt lease token (chosen) | every write binds to the exact attempt; stale writers hit 0 rows; natural for heartbeats | one extra column and a rule every write must include | chosen |
| Separate `run_attempts` table with unique owner row | clean history of attempts | more joins and a new table for M3; could be added later if attempt history needs its own rows | deferred; events already record attempts |
| External distributed lock (Redis lock) | familiar | Redis is not authoritative; a restart loses locks; two sources of truth | rejected |
| Exactly-once execution | ideal | not achievable with a database and a queue; side effects and crashes make it a distributed-systems promise this platform cannot keep | rejected; document at-least-once semantics |

## Decision

Every claim mints a UUID `attempt_token` stored on the run row (along with `lease_owner`,
`lease_expires_at`, `attempt = attempt + 1`, `started_at`). All subsequent writes by that worker
include `AND status='running' AND attempt_token = :token`; a guarded update that matches zero
rows is a lost-lease signal: the worker aborts, emits no terminal event and logs
`stale_worker_rejected`.

- **Heartbeat** every `HEARTBEAT_SECONDS` (default 5) extends `lease_expires_at = now() + lease_ttl`
  (default 30 s) with the token guard.
- **Reaper** (any worker, guarded by row updates): `status='running' AND lease_expires_at < now() -
  grace` (default grace 10 s) → if attempts remain: `queued` + `run.recovered` +
  `run.retry_scheduled` with backoff; else `failed` (or `cancelled` if a cancel was requested with
  the expired lease). Reaper updates also carry the current token to avoid racing with a late
  heartbeat/completion.
- **At-least-once** execution is documented: a run may execute twice (old attempt side effect +
  new attempt). M2's runner has no external side effects; M4 approvals and budgets are bound to
  the attempt token.

## Consequences

- Positive: a single-writer invariant per attempt is enforceable by SQL; recovery is measurable
  from raw timestamps; no extra infrastructure.
- Negative (accepted trade-off): a worker that loses its lease mid-side-effect leaves a real
  side effect behind; reconciliation of side effects (idempotency keys, compensations) is
  explicitly a workload concern, not solved by fencing alone.
- Negative: heartbeats cost a write every 5 s per running run; measure at 50 concurrent runs.
- Harder later: attempt-level history (if needed) may move to a `run_attempts` table; the token
  remains the fencing value.

## Revisit trigger

Reopen if heartbeat write load shows up in p95 under 50 concurrent runs, if a workload needs
side-effect compensation, or if attempt history queries become expensive and justify a separate
table.

## Spec vs reality

Not implemented yet. Fill after M3.
