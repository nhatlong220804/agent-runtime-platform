# 003 - Triggers, Event Stream, Observability and Crash Recovery

| Field | Value |
|---|---|
| Author | Nguyen Hong Nhat Long |
| Date | 2026-12-17 |
| Status | in progress (M3-T01..T16 implemented — triggers + schedules + cursor/SSE; lease/token fencing + reaper + zombie rejection; observability; 30/50 load; 100k-event query bench; complete chaos suite incl. reconciler + RetryScheduler failover; 16/17 tasks) |
| Milestone | [M3](../milestones/M3-scheduler-observability-recovery.md) |
| Related ADRs | [004-trigger-identity-and-schedule](../adr/004-trigger-identity-and-schedule.md), [005-recovery-fencing](../adr/005-recovery-fencing.md), [007-observability-standard](../adr/007-observability-standard.md) |
| Measured results | `reports/load_test.md` complete (30/50 concurrent; GET p95 met, POST p95 469/695 ms missed, 0 errors); `reports/m3-observability.md` complete; `reports/event_query.md` complete (100k events/5k runs, all query p95 6.9-11.6 ms < 200 ms, index scans confirmed); `reports/chaos.md` complete (worker kill 40.565 s, zombie 40.350 s, Redis crash restart 4 lost jobs all re-enqueued once/attempt 1 in 26.451 s, duplicate scheduler one cron run +200.7 ms, DB outage readiness 503/200 recovery 0.444 s, poison failed at attempt 2; RetryScheduler failover BUG-018 + retry ceiling BUG-019) |

## 1. Problem and why now

M1 has one trigger (HTTP API) and an inert runner. M2 gives it a real sandbox and a workspace
store. Neither has an operator view, a schedule, or any evidence that the platform survives a
worker dying mid-run. A shared platform lets teams package an AI agent once, then run it on a
schedule, on demand or from chat, each run in its own isolated environment, with a run-status
view that separates blocked, failed and healthy runs.

M3 makes the platform operable under three questions an operator will always ask:

1. **Why is this run not finished?** Queue wait, worker missing, stuck lease, retry backoff,
   timeout kill, dependency down. Each has a distinct, visible answer.
2. **Did a crash corrupt state?** A killed worker must never turn an unfinished run into a false
   success, and two workers must never both own one attempt.
3. **How does it degrade?** Redis restart, duplicate scheduler instances, database errors: the
   behaviour is designed, tested and measured, not discovered in production.

## 2. Goals / non-goals

- Goal: one run contract across four trigger types — `api`, `cron`, `webhook`, `chat` (chat is a
  thin API variant with its own trigger metadata; no chat UI) — with deterministic dedup at the
  source.
- Goal: durable event stream that is the single source of truth for the run timeline, exposed as
  paginated history and as SSE for live updates with a documented reconnect contract.
- Goal: structured JSON logs, OpenTelemetry traces correlated to `run_id`/`attempt`, and
  Prometheus metrics with bounded cardinality.
- Goal: heartbeat + per-attempt lease token (fencing) + a stale-run reaper; a killed worker is
  detected and the run is requeued or failed by policy, never silently lost or falsely succeeded.
- Goal: measured evidence at scale: 30-50 concurrent runs, 100k-event query latency, worker-kill
  recovery, Redis restart, duplicate scheduler, database outage.
- Non-goal: distributed multi-region scheduling, exactly-once external side effects, long-term
  telemetry storage, auto-remediation of arbitrary failures, a full identity provider.
- Non-goal: making SSE the source of truth or requiring it for correctness.

## 3. Constraints (hard numbers)

| Constraint | Value | Source |
|---|---|---|
| Concurrent runs in load test | 30-50 | ROADMAP target |
| API p95 under that load | <= 150-200 ms target for control-plane calls | ROADMAP target; measured value replaces it |
| Event table volume for query test | 100,000 synthetic events | ROADMAP target |
| Event query latency | < 200 ms for paginated history and filtered list | ROADMAP target |
| Recovery detection target | < 60 s from kill to requeued/failed with timings | ROADMAP target |
| Queue wait is a first-class metric | p50/p95 reported separately from run duration | OBSERVABILITY_AND_EVIDENCE.md |
| Prometheus label rules | no `run_id`, no `attempt`, no raw input in labels | this design |
| Time box | one milestone; load and chaos harnesses are scripts, not ad-hoc terminals | ../../CONTRIBUTING.md |

## 4. Options considered

| Option | How it works | Why rejected / chosen | Evidence |
|---|---|---|---|
| In-process scheduler loop per API instance | `asyncio` sleep + create run | duplicate slots when more than one API process runs; no durable schedule state | rejected |
| Leader election / external lock service | only one scheduler instance may fire | new dependency; advisory lock already gives mutually exclusive ticks in PostgreSQL | ADR 004 |
| PostgreSQL advisory lock + unique trigger identity (chosen) | scheduler transaction locks, computes slot, inserts run with `trigger_key` unique | no new service, dedup is a constraint, overlapping instances are safe | ADR 004 |
| Cron catch-up burst after downtime | run every missed slot | turns one outage into a retry storm; M3 default is skip missed slots, documentation explicit | ADR 004; revisit trigger is a workload that needs catch-up |
| In-memory event bus for SSE | publish to SSE subscribers | loses events across API instances and restarts; SSE would become the source of truth | rejected; DB-backed replay |
| DB polling / LISTEN-NOTIFY for SSE | API streams persisted events by `seq` cursor | correct across N API instances; poll interval bounds latency, acceptable under 1 s | chosen: cursor over `(run_id, seq)`; LISTEN/NOTIFY is an optimisation, not a dependency |
| Stale detection with `status + updated_at` only | check timestamp, requeue | a zombie worker can still write terminal later; two writers race | rejected; ADR 005 |
| Per-attempt lease token fencing (chosen) | each claim mints an attempt token held in the run row; all writes guard on token + status | one writer per attempt; failed guard = zero rows, no event | ADR 005 |
| OTel SDK with OTLP export + in-memory exporter in tests | spans per attempt, propagates traceparent through queue metadata | standard, low effort, testable assertions on span names | chosen; ADR 007 |
| Custom trace tables only | write spans to Postgres | reinvents OTel; no ecosystem; useful only if OTel too heavy, which it is not | rejected |

## 5. Design

### 5.1 Components

```
 Scheduler loop (worker-process role, N instances allowed)
   │  every SCHEDULER_TICK_SECONDS (default 1s)
   │  1. acquire pg_try_advisory_lock(SCHEDULER_LOCK_ID); if false → idle
   │  2. SELECT due schedules WHERE next_run_at <= now() FOR UPDATE SKIP LOCKED LIMIT 20
   │  3. for each: compute next_run_at from cron_expr (timezone), insert run with
   │     trigger='cron', trigger_key=sha256(schedule_id + '|' + scheduled_slot_utc)
   │     (unique constraint absorbs overlap) → commit → enqueue run id
   │  4. release lock
   ▼
 triggers:  POST /runs (api)   POST /webhooks/{source} (HMAC + replay window)
            POST /agents/{name}/run (chat — same path, trigger_type='chat')
   ▼
 events:    run_events table (source of truth) ──► GET /runs/{id}/events?after_seq=&limit=
                                                    ▲
                                              SSE GET /runs/{id}/events/stream (cursor by seq,
                                              Last-Event-ID replay, poll interval 250-500ms)
   ▼
 workers:   claim → attempt_token + lease_expires_at → heartbeat every HEARTBEAT_SECONDS (5s)
            lease TTL 30s; completion/cancel guarded by attempt_token
   ▼
 reaper:    every REAPER_TICK_SECONDS: running AND lease_expires_at < now() - grace
            → requeue (attempts left) or fail(lease_expired); guarded, emits run.recovered
   ▼
 telemetry: OTel traces (one per attempt) + Prometheus metrics + JSON logs
```

### 5.2 Interfaces

```text
POST /runs?trigger_type=api|chat         (M1 contract; default api; chat is a thin variant;
                                          cron/webhook rejected 422)
POST /webhooks/{source}
  Headers: X-Signature: sha256=<hex(HMAC_SHA256(secret, timestamp + "." + raw_body))>
           X-Timestamp: unix seconds (|now - ts| <= 300)
  Body:    JSON object with the same run-create fields as POST /runs (agent_name,
           agent_version, input, timeout_seconds?, max_attempts?)
  Rules:   HMAC verified in constant time; source secrets come from the WEBHOOK_SECRETS JSON
           object (source -> secret); unknown source → 404; bad signature → 401;
           missing/invalid/skewed timestamp → 401; signed body failing run validation → 422
           trigger_key defaults to sha256("webhook|" + source + "|" + raw_body) unless the
           source supplies a delivery id header (X-Delivery-Id) → dedupe on that
  Responses: 201 new | 200 replay of identical delivery | 409 idempotency_conflict

POST /schedules                         create cron schedule (agent_name, agent_version, cron_expr,
                                        timezone, input, timeout_seconds?, max_attempts?, enabled) → 201
                                        schedule with computed next_run_at; validation 422
GET  /schedules?enabled=true            {items, count} ordered by next_run_at, id (with next_run_at)
PATCH /schedules/{id}                   partial {enabled?, cron_expr?, timezone?} → recompute
                                        next_run_at on expression/timezone change or enable;
                                        404 schedule_not_found; no-op patch is idempotent
GET  /runs/{id}/events?after_seq=&limit=  paginated, ascending seq; after_seq exclusive;
                                        {items, limit, offset, count, after_seq}; offset stays for
                                        M1 compatibility and cannot be combined with after_seq;
                                        count = filtered total with seq > after_seq
GET  /runs/{id}/events/stream           text/event-stream; replay from Last-Event-ID (seq);
                                        polls DB every SSE_POLL_MS (300 ms); heartbeats every
                                        SSE_HEARTBEAT_SECONDS (15 s) as `: ping`; ends after
                                        terminal event or when run terminal with no events left
GET  /metrics                           Prometheus text, low-cardinality labels only
GET  /health/live, /health/ready        unchanged; ready = db + queue + (scheduler stale?) policy
```

**Run row additions (Alembic, nullable for M1 rows):**

| Column | Type | Meaning |
|---|---|---|
| `trigger_type` | varchar(16) | `api`, `cron`, `webhook`, `chat` |
| `trigger_key` | varchar(128) null | unique partial index; non-null for cron/webhook/chat |
| `schedule_id` | uuid null | FK to `schedules`, null for api/webhook |
| `attempt_token` | uuid null | minted on each claim; fencing value |
| `lease_owner` | varchar(128) null | worker id (host, pid, instance) |
| `lease_expires_at` | timestamptz null | heartbeat extends to now + lease TTL |
| `trace_id` | varchar(32) null | OTel trace id for the attempt |

Unique index: `CREATE UNIQUE INDEX ux_runs_trigger_key ON runs(trigger_key) WHERE trigger_key IS NOT NULL`.
`claim` updates `status='running', attempt=attempt+1, attempt_token=gen_random_uuid(), lease_owner=worker, lease_expires_at=now()+ttl, started_at=now()` under a guarded update. Every later write includes `AND attempt_token = :token`.

### 5.3 Data contract

**Schedule:** `id uuid pk`, `agent_name varchar(100)`, `agent_version varchar(64)`,
`cron_expr varchar(64)` (5-field POSIX, evaluated in `timezone`), `timezone varchar(64)`
(IANA), `input jsonb`, `timeout_seconds int`, `max_attempts int`, `enabled bool`,
`next_run_at timestamptz`, `last_slot_utc timestamptz null`, `created_at`, `updated_at`.

**Trigger key** — deterministic, single writer:

- cron: `sha256("cron|" + schedule_id + "|" + scheduled_slot_utc_iso + "|" + agent_version)`
  where `scheduled_slot_utc_iso` is the slot computed from the schedule's timezone; a DST
  duplicate hour is two distinct slots and two runs; a skipped hour produces zero runs and a
  warning log.
- webhook: `X-Delivery-Id` if supplied, else `sha256("webhook|" + source + "|" + raw_body)`.
  Raw body hash is stable because the body is stored as delivered.
- chat: derived from the caller-supplied `Idempotency-Key` scoped per agent:
  `sha256("chat|" + agent_name + "|" + idempotency_key)`; same per-agent replay/conflict rule
  as API, and the raw key is never exposed through `trigger_key`.

**Recovery policy (explicit):**

| Stale case | Condition | Action | Events |
|---|---|---|---|
| lease expired, attempts remain | `status='running' AND lease_expires_at < now() - grace AND attempt < max_attempts` | `queued` with backoff, `available_at = now() + backoff(attempt)` | `run.recovered`, `run.retry_scheduled` |
| lease expired, attempts exhausted | same but `attempt >= max_attempts` | `failed`, `error_code='lease_expired'` | `run.recovered`, `run.failed` |
| cancel requested while running and owner gone | `cancel_requested` flag present on expired lease | `cancelled` | `run.recovered`, `run.cancelled` |
| reaper races with worker completion | guarded update — worker already ended with token | reaper updates zero rows, emits nothing | none |

Backoff formula is the M1 one: `min(base * 2**(attempt-1), cap)`. `grace` default 10 s beyond
lease expiry; both configurable through env with defaults in CONSTRAINTS.

**SSE contract:**

- `id: <seq>` on each event; data is the same JSON as the history API.
- On connect with `Last-Event-ID: N`, server replays events with `seq > N` from the DB, then
  streams new ones found by polling every `SSE_POLL_MS` (default 300 ms).
- The stream closes after a terminal event; clients fall back to the history endpoint.
- A disconnected client loses nothing: history is the authority.

### 5.4 Failure modes

| Failure | Detected by | System behavior | Operator sees | Test |
|---|---|---|---|---|
| Worker killed mid-run | lease expires | reaper requeues with backoff (policy above) | `run.recovered` event, attempt increments | `chaos_worker_kill` (real) |
| Zombie worker finishes after reaper | guarded update hits 0 rows | no terminal event, no overwrite; log `stale_worker_rejected` | none (correct outcome) | `test_zombie_worker_cannot_terminate` |
| Two workers claim same job | `UPDATE ... WHERE status='queued' AND row_version=?` one wins | second gets 0 rows, releases | none | `test_two_claimers_one_winner` |
| Two schedulers tick together | advisory lock + unique `trigger_key` | one run per slot | single `run.created` | `chaos_duplicate_scheduler` (real) |
| Redis restart with queued runs | reconciliation scan: `queued` rows whose `available_at <= now - reconcile_age` with no live job (RQ job id = run id is idempotent) re-enqueued | at least once dispatch, one run | queue healthy again | `chaos_redis_restart` (real) |
| Worker cannot reach Redis | enqueue/dequeue error | run stays `queued` durably; readiness of worker loop false; no false running | `queue_unavailable` | `test_queue_unavailable_after_commit` |
| DB down | readiness probe, request errors | `ready=false`, 503 typed, no local fallback | `/health/ready` 503 | `test_db_outage_readiness` |
| Clock skew worker vs DB | all deadlines computed from DB time or synced clock | `lease_expires_at` set from database `now()`; worker lease TTL derived from `clock_timestamp()` tolerance | possible early/late heartbeat, no false steal within skew bound | documented |
| Poison run recovered repeatedly | `recovery_count` metric + events | at attempt limit → failed; alert candidate | `run.failed` with `lease_expired` | `test_poison_run_stops` |
| SSE client slow / disconnecting | write error | close connection; DB unaffected | client reconnects with `Last-Event-ID` | `test_sse_reconnect_replays` |
| Duplicate webhook delivery | unique `trigger_key` | 200 replay, original run returned | same | `test_webhook_replay` |
| Webhook signature invalid or ts skewed | HMAC/timestamp check | 401, no run created | 401 | `test_webhook_bad_signature` |

## 6. Rollout and rollback

- Migration is additive: new nullable columns + new tables + indexes. Old M1 rows keep
  `trigger_type='api'`. Downgrade removes the new objects only after no worker is running.
- Feature flags: `SCHEDULER_ENABLED`, `REAPER_ENABLED`, `SSE_ENABLED`, `OTEL_ENABLED` read at
  process start, logged once. Defaults: scheduler off in tests, on in compose.
- Rollback: stop schedulers/reapers first, then revert the image; queued runs created by cron
  simply stay `queued` and are processed by the previous worker or cancelled explicitly. No run
  history is deleted by rollback.
- The advisory lock is a session-level lock on a dedicated connection; on crash the connection
  closes and the lock releases — no stale lock state.

## 7. How we will know it works

| Metric | Definition | Method | Threshold | Report |
|---|---|---|---|---|
| API p50/p95/p99 | HTTP latency of `GET /runs`, `GET /runs/{id}`, `POST /runs` under load | scripted load harness; record CPU, workers, RPS, duration | p95 <= 150-200 ms target (measured value recorded) | `load_test.md` |
| Queue wait p50/p95 | `started_at - created_at` for runs | same harness | reported | `load_test.md` |
| End-to-end run time p50/p95 | finished - created, with `work_seconds` fixture | same | reported | `load_test.md` |
| Error rate | non-2xx / total | same | 0 unexpected errors | `load_test.md` |
| Recovery time | kill epoch ms → reaper requeue epoch ms | chaos script writes raw timeline JSON | < 60 s target | `chaos.md` |
| Zombie immunity | terminal events for a run after reaper requeued it | chaos assertions + DB query | 0 | `chaos.md` |
| Redis restart | runs lost after restart | chaos | 0 lost, all queued eventually run | `chaos.md` |
| Duplicate scheduler | extra runs per slot | chaos: two schedulers, same due schedule | 0 extra | `chaos.md` |
| Event query | `GET /runs/{id}/events?after_seq&limit`, `GET /runs?status=` with 100k events | seeded events + EXPLAIN ANALYZE | < 200 ms; plan uses indexes | `event_query.md` |
| Telemetry sanity | spans for one run contain expected names; no `run_id` in metric labels | in-memory exporter + metrics scrape assertion | 100% expected spans present | `reports/m3-observability.md` (or inside chaos) |

Load harness: Python `asyncio` + `httpx` script in `scripts/load_test.py` with a recorded
`work_seconds` runner, random seeds for inputs, and a raw JSON result plus a committed markdown
summary. Load test is not part of PR CI; it runs on a controlled machine and in nightly.

## 8. Risks

| Risk | Likelihood | Impact | Mitigation | Early signal |
|---|---|---|---|---|
| Wall-clock timing makes tests flaky | medium | CI red, lost trust | fake/injectable clock for correctness tests; wall-clock only in measured load/chaos; no sleeps in unit tests | tests pass locally fail on CI |
| Recovery logic double-recovers | low | duplicate attempts | every reaper update guarded by status + token; property tests | `recovery_count > attempts` |
| Redis at-least-once duplicate enqueue runs a job twice | medium | second worker wastes work but cannot double-own | claim only from `queued` with row guard | duplicate claim logs |
| Trace context lost through RQ | medium | disconnected traces | carry `traceparent` in RQ job metadata; fallback: start new trace linked by `run_id` attr | spans with no parent |
| Metrics cardinality explosion | medium | Prometheus memory | forbid run_id/attempt labels; review scrape names in test | `/metrics` line count > expected |
| Docker / multiple workers compete for small RAM in load test | medium | noisy timings | record CPU/RAM limits; use small worker count; report environment | p95 jumps > 2x between runs |
| SSE connections hold threads under load | low-medium | API p95 degrades | async generators in FastAPI; connection cap; events stream reads via cheap indexed queries | p95 rises with #SSE clients |
| Scope creep into auth/identity | medium | milestone slips | webhook HMAC is the only auth in M3; identity platform is a non-goal | PR mentions OAuth/SSO |

## 9. Open questions

- [ ] Do missed cron slots skip or catch up after downtime? Default: skip, log a warning, one
  event per missed slot shape (not per miss). Revisit if a real workload needs catch-up.
- [ ] What is the exact `reconcile_age` before re-enqueue (default 30 s)? Decide with load data.
- [ ] Should reaper run in every worker or as one elected role? Default: every worker may run
  reaper; guarded updates make it safe; measure contention at 50 workers.
- [ ] Which OTel exporter ships in compose? Console + OTLP env placeholder; a local collector is
  optional in M6 only if a dashboard needs it.
- [ ] Does chat need a dedicated endpoint in M3, or is `trigger_type=chat` on `POST /runs` enough?
  Default: enough; no chat UI.

## 10. Spec vs reality

Not implemented yet. Fill after M3.

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| | | | |
