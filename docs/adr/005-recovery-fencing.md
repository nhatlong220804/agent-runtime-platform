# ADR 005 — Lease Token Fencing for Worker Recovery

| Field | Value |
|---|---|
| Status | accepted (M3-T17) — attempt-token fencing, heartbeat/lease, guarded reaper and zombie rejection implemented and verified; chaos recovery 40.565 s kill / 40.350 s zombie (< 60 s target) with clock-skew and RQ-scheduler limitations recorded |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/003-scheduler-observability-recovery.md |

## Context

M1 detects a stale running row by timestamp but does not yet let a second worker safely take
over. M3 must prove that a killed worker cannot turn an unfinished run into a false success and
that an old attempt cannot write after a newer attempt owns the run. Heartbeats are the liveness
signal, but a stale timestamp alone cannot stop the old process from writing a terminal state
when it wakes up.

A killed worker mid-run must recover in measured time with no duplicate owner and no false
success.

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

Filled at M3-T17 after implementation, lease tests and chaos runs.

| Spec said | Reality was |
|---|---|
| Every claim mints a UUID `attempt_token`; all later writes guard on status + token; stale writers match zero rows and emit no terminal event | Implemented (`0003_m3_leases`, `RunService.claim`/`heartbeat`/Worker transitions); stale token writes affect 0 rows even with matching `row_version`; stale worker logs `stale_worker_rejected` and emits no terminal event; PG zombie test + unit tests |
| Heartbeat every `HEARTBEAT_SECONDS` (5 s) extends `lease_expires_at` by `LEASE_TTL_SECONDS` (30 s) | Implemented with configurable defaults (5 s/30 s); heartbeat extends lease only under token guard; Worker runs heartbeat from `check_continue` during execution, so a CPU-bound/unresponsive agent is detected by lease expiry rather than a separate timer thread |
| Lease deadlines computed from database clock (`now()`/`clock_timestamp()`) so worker/DB skew cannot cause false steals | Not implemented that way: lease timestamps use the injectable application clock (`SystemClock` in production, `FakeClock` in tests) like M1; clock skew between replicas/database is untested and recorded as a limitation in design 003 §10. The fencing token, not timestamp precision, is the safety guard |
| Reaper in every worker, guarded update; grace 10 s; queued+backoff, failed `lease_expired`, or cancelled on expired lease; emits `run.recovered` + follow-up event | Implemented (`service/reaper.py`, guarded by status + row_version + candidate attempt_token + lease_expires_at equality); 5 PG branch/race tests + unit tests; double-reaper/completion/late-heartbeat candidates affect 0 rows and emit nothing |
| Recovery target < 60 s kill to requeued/failed; zombie cannot overwrite newer attempt | Measured on compose stack: kill → `run.recovered` 40.565 s, attempt 2 start 42.517 s, terminal 52.862 s; frozen zombie recovery 40.350 s with stale `heartbeat` and `complete_success` rejected, events unchanged, single terminal attempt 2; poison `max_attempts=2` failed `lease_expired` at attempt 2 with no attempt 3 (`reports/chaos.md` §1) |
| Delayed retry jobs dispatched reliably after owner crash; backoff delay respected | RQ built-in scheduler lock had no failover and floored scheduled timestamps to whole seconds: killing the lock-owning worker stalled retry dispatch ~61 s (BUG-018) and a job could run ~44 ms before DB `available_at`, be skipped, and leave the run queued with no live job (BUG-019). Fixed with per-worker `RetryScheduler` (1 s tick, 5 s lock TTL, owner-only `enqueue_scheduled_jobs`) and `ceil_schedule_time` (`enqueue_at` at whole-UTC-second ceiling >= `available_at`); integration/unit tests + chaos rerun pass |
| Redis restart with queued runs does not lose runs | Implemented `Reconciler` (5 s tick, 30 s queued age) scanning queued runs with no job in RQ queue/scheduled registry (started jobs ignored; RQ job ids are random, not run-id equality) and re-enqueuing; crash restart with 4 queued runs lost all queue jobs and all 4 runs succeeded attempt 1 once in 26.451 s (`reports/chaos.md` §1.4) |
| At-least-once execution is documented; no exactly-once promise; side effects are a workload concern | Documented in README/design/reports; queue duplicates are safe under claim guard; external side-effect compensation is not implemented (accepted limitation, M4 approvals/budgets bind to attempt token) |
| `lease_owner` identifies the worker; reaper contention at 50 workers measured | `lease_owner` is informational; compose sets the same `WORKER_ID=worker-compose-1` for both worker containers, so logs/lease owner are not unique per replica (attempt tokens provide fencing). Reaper contention was exercised with 2 workers (chaos) and 1 worker load, not 50 workers |
