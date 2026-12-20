# ADR 004 — Trigger Identity and Scheduler Deduplication

| Field | Value |
|---|---|
| Status | accepted (M3-T17) — trigger identity, cron/webhook/chat triggers, scheduler dedupe and DST implemented and verified; real duplicate-scheduler chaos produced one run per slot |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/003-scheduler-observability-recovery.md |

## Context

M3 adds cron, webhook and chat triggers alongside the existing API trigger. Multiple scheduler
instances may run (compose and later k8s), clocks drift, and a webhook provider may deliver the
same event twice. A duplicate scheduler tick or delivery must not create two runs for one logical
event. Conversely, a missed slot after downtime must not become a retry storm by accident.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| In-process scheduler loop in each API process | simplest | every API replica fires the slot; duplicate runs guaranteed | rejected |
| Dedicated single scheduler process | easy to reason about | single point of failure; restarts lose ticks unless state is durable | rejected; scheduler is a role any worker can take |
| Leader election / external lock service | one active scheduler | new dependency (etcd/ZooKeeper) for a problem PostgreSQL already solves | rejected |
| PostgreSQL advisory lock + unique trigger identity (chosen) | mutually exclusive ticks; unique constraint absorbs overlap; no new service | a lock connection must be handled carefully (session-level release on crash) | chosen |
| Catch-up all missed cron slots | nothing skipped | outage turns into burst of duplicates/backlog | rejected; default skip + warning |
| Deduplicate in memory / LRU of recent keys | cheap | lost on restart and not shared across instances | rejected |

## Decision

- **Scheduler tick:** a dedicated connection takes `pg_try_advisory_lock(SCHEDULER_LOCK_ID)`; while
  held, select due schedules (`next_run_at <= now() FOR UPDATE SKIP LOCKED LIMIT 20`), compute the
  next slot from `cron_expr` in the schedule's IANA timezone, insert the run with
  `trigger_type='cron'`, `schedule_id`, and a deterministic `trigger_key`, commit, enqueue the run
  id, then release the lock. `trigger_key = sha256("cron|" + schedule_id + "|" +
  scheduled_slot_utc_iso + "|" + agent_version)` with a unique partial index on
  `runs(trigger_key)`.
- **Missed slots:** skipped, with a warning log naming the slot; no catch-up burst. Revisit only
  if a real workload requires catch-up, then with a bounded catch-up policy.
- **Webhook:** HMAC-SHA256 over `timestamp + "." + raw_body` with a 300 s replay window and
  constant-time compare; `trigger_key` from `X-Delivery-Id` when supplied, otherwise a hash of
  the raw body. Unknown source → 404, bad signature → 401, duplicate delivery → 200 replay.
- **Chat:** thin variant of the API trigger (`trigger_type='chat'`) with the caller's
  `Idempotency-Key`; no chat UI in M3.
- **DST:** a repeated local hour is two distinct UTC slots (two runs); a skipped local hour
  produces zero runs and one warning log line.

## Consequences

- Positive: one logical trigger event maps to at most one run by a database constraint, not by
  application timing; lost ticks are visible, not silent; no extra dependency.
- Negative (accepted trade-off): a missed slot is not retried automatically; webhook body hashing
  requires reading the raw body before JSON parsing.
- Negative: the advisory lock relies on a connection that can die cleanly; on crash the session
  closes and the lock releases. Tests must cover two scheduler instances racing.
- Harder later: high-frequency schedules (sub-minute) will need a different tick strategy; document
  the supported minimum.

## Revisit trigger

Reopen if a workload needs catch-up after downtime, if schedule granularity below the tick
interval is required, or if measured scheduler contention at 50 workers creates lock waits.

## Spec vs reality

Filled at M3-T17 after implementation and the real-stack chaos run.

| Spec said | Reality was |
|---|---|
| PostgreSQL advisory-lock scheduler tick + unique `trigger_key`; two scheduler instances produce one run per slot | Implemented (`scheduler/loop.py` `pg_try_advisory_lock` + `FOR UPDATE SKIP LOCKED LIMIT 20` + deterministic trigger key partial unique index); PG overlap tests and real chaos with two scheduler-enabled worker containers on a due `* * * * *` slot produced exactly one cron run at +200.7 ms (`reports/chaos.md` §1.5) |
| Missed cron slots skip with a warning, no catch-up burst | Implemented and tested: `scheduler_skipped_missed_slots` names due/first skipped/next slot; `next_run_at` advances strictly after now; overdue run fires once (9 PG scheduler tests) |
| DST: repeated local hour = two UTC slots/runs; skipped hour = zero runs + warning | Implemented with tzdata fold 0/1 round-trip validation and UTC ordering; fall-back 2 runs and spring-forward 0 runs + warning tests; missed-slot warning covers skipped wall time |
| Deterministic cron trigger key from schedule id, scheduled slot UTC ISO and agent version separated by pipe | Implemented exactly (`cron_trigger_key`); schedule updates recompute `next_run_at`; an existing slot trigger key is absorbed as duplicate |
| Webhook: HMAC-SHA256 over `timestamp.raw_body`, ±300 s window, constant-time compare, `X-Delivery-Id` else raw body hash, 404/401/200/201/409 | Implemented (`api/webhooks.py`); signed invalid body 422; queue failure after commit returns 503 durable `queued`; 2 PG duplicate/race tests + unit/API suites (`tests/unit/test_webhooks.py`, `tests/api/test_webhooks_api.py`, `tests/integration/test_webhook_postgres.py`) |
| Chat: thin API variant with caller Idempotency-Key; no dedicated endpoint/UI | Implemented as `POST /runs?trigger_type=chat` with an agent-scoped hash of the idempotency key (raw key never exposed); cron/webhook rejected 422; unit/API tests |
| Scheduler is a role any worker can take; no external lock service; no new dependency | Implemented as a worker thread behind `SCHEDULER_ENABLED` (compose true, default false); PostgreSQL advisory lock uses a dedicated autocommit connection that releases on crash; only new dependency is `tzdata` for IANA zones |
| High-frequency schedules / supported minimum | 5-field POSIX cron parser supports minute granularity; sub-minute schedules are not supported in M3 (revisit trigger above) |
| Delayed retry/backoff dispatch is reliable after owner crash | RQ's built-in startup-only scheduler lock had no failover (BUG-018) and integer-second scheduled timestamps could run before DB `available_at` (BUG-019); fixed with per-worker `RetryScheduler` (5 s lock TTL) and `ceil_schedule_time` whole-second ceiling, covered in ADR 005 / `reports/chaos.md` §2 |
