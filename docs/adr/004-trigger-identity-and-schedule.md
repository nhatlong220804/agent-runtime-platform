# ADR 004 — Trigger Identity and Scheduler Deduplication

| Field | Value |
|---|---|
| Status | proposed (accepted at M3 start; not implemented) |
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

Not implemented yet. Fill after M3.
