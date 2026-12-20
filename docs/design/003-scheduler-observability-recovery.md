# 003 - Triggers, Event Stream, Observability and Crash Recovery

| Field | Value |
|---|---|
| Author | Nguyen Hong Nhat Long |
| Date | 2026-12-17 |
| Status | implemented and verified (M3-T17) — 17/17 tasks; all four M3 reports complete (8/15 total); ADR 004/005/007 accepted; Spec vs reality and recorded limitations in §10 |
| Milestone | [M3](../milestones/M3-scheduler-observability-recovery.md) |
| Related ADRs | [004-trigger-identity-and-schedule](../adr/004-trigger-identity-and-schedule.md), [005-recovery-fencing](../adr/005-recovery-fencing.md), [007-observability-standard](../adr/007-observability-standard.md) |
| Measured results | `reports/load_test.md` complete (30/50 concurrent; GET p95 met, POST p95 469.31/695.40 ms missed target, 0 errors); `reports/m3-observability.md` complete; `reports/event_query.md` complete (100k events/5k runs, all query p95 6.9-11.6 ms < 200 ms, indexes confirmed); `reports/chaos.md` complete (worker kill 40.565 s, zombie 40.350 s, Redis crash restart 4 lost jobs all re-enqueued once/attempt 1 in 26.451 s, duplicate scheduler one cron run +200.7 ms, DB outage readiness 503/200 recovery 0.444 s, poison failed at attempt 2; RetryScheduler failover BUG-018 + retry ceiling BUG-019); reports index 8/15 complete (M3-T17) |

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
| Redis restart with queued runs | reconciler tick scans queued rows with `available_at <= now - RECONCILE_AGE_SECONDS` and no job in RQ queue/scheduled registry (started jobs ignored; RQ job ids are random, not run id) re-enqueues; claim guard keeps one attempt | at least once dispatch, one run | queue healthy again | `chaos_redis_restart` (real; `reports/chaos.md` §1.4) |
| Worker cannot reach Redis | enqueue/dequeue error | run stays `queued` durably; readiness of worker loop false; no false running | `queue_unavailable` | `test_queue_unavailable_after_commit` |
| DB down | readiness probe, request errors | `ready=false`, 503 typed, no local fallback | `/health/ready` 503 | `test_db_outage_readiness` |
| Clock skew worker vs DB | lease timestamps use the injectable application clock (`SystemClock`/`FakeClock`), not SQL `now()`; worker/DB skew is untested | `lease_expires_at` set from application clock like M1; fencing token, not timestamp precision, is the safety guard | skew not tested; recorded as a limitation in §10 | `tests/unit/test_service.py`, ADR 005 |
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

All resolved at M3-T17:

- [x] Do missed cron slots skip or catch up after downtime? **Skip**, log a warning naming the
  skipped slot(s), no catch-up burst; `next_run_at` advances strictly after now. Tested with
  fall-back/spring-forward and overdue slots; revisit only for a workload that needs catch-up.
- [x] What is the exact `reconcile_age` before re-enqueue (default 30 s)? **30 s default** with a
  5 s reconciler tick (`RECONCILE_TICK_SECONDS=5`, `RECONCILE_AGE_SECONDS=30`); crash-restart
  chaos reconciled 4 lost queue jobs once in 26.451 s from worker start to terminal. Not tuned
  with production load beyond that measurement.
- [x] Should reaper run in every worker or as one elected role? **Every worker may run the reaper**
  (and reconciler); guarded updates make concurrent ticks safe. Verified with 2 workers in chaos
  and 1 worker load; contention at 50 workers is unmeasured.
- [x] Which OTel exporter ships in compose? **No collector ships**; compose sets `OTEL_ENABLED=true`
  without an OTLP endpoint, so spans are local/dropped. Tests use `InMemorySpanExporter`; a local
  collector remains an M6 option only if a dashboard needs it.
- [x] Does chat need a dedicated endpoint in M3, or is `trigger_type=chat` on `POST /runs` enough?
  **Enough**: `POST /runs?trigger_type=chat` with an agent-scoped hashed trigger key; no chat UI
  or separate endpoint in M3.

## 10. Spec vs reality

Filled at M3-T17 after all M3 tasks. Every row points to the committed report/test or ADR that
records the measured behaviour; misses and limitations are stated, not hidden.

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| One run contract across API/cron/webhook/chat with deterministic dedup; scheduler advisory lock + deterministic trigger key; missed slots skip with warning; DST repeated hour = 2 runs, skipped hour = 0 runs + warning | Implemented as specified: unique partial index on `runs.trigger_key`, cron key includes agent_version, webhook HMAC ±300 s + delivery-id/body-hash dedupe, chat agent-scoped hashed key; DST/overlap tests on PG; real duplicate-scheduler chaos with 2 scheduler-enabled workers produced one cron run at +200.7 ms (`reports/chaos.md` §1.5) | None; 5-field cron supports minute granularity only (sub-minute unsupported); ADR 004 accepted | [004](../adr/004-trigger-identity-and-schedule.md) |
| Attempt-token fencing + 5 s heartbeat / 30 s lease TTL + guarded reaper (grace 10 s; requeue/fail/cancel) + zombie rejection; recovery target < 60 s | Implemented; worker-kill chaos recovered at 40.565 s (attempt 2 start 42.517 s, terminal 52.862 s), frozen zombie at 40.350 s with stale heartbeat and complete_success rejected and events unchanged; poison `max_attempts=2` failed `lease_expired` with no attempt 3; PG zombie/reaper tests (`reports/chaos.md` §1.1–1.3, §1.7) | None; heartbeat runs from worker `check_continue`, so an unresponsive agent is detected by lease expiry | [005](../adr/005-recovery-fencing.md) |
| Lease deadlines computed from the database clock (`now()`/`clock_timestamp()`) so worker vs DB skew cannot cause false steals; unique `lease_owner` per worker | Lease timestamps use the injectable application clock (`SystemClock` production / `FakeClock` tests) like M1; worker/DB clock skew is untested; `lease_owner` is informational and compose sets the same `WORKER_ID=worker-compose-1` on both workers. Attempt tokens, not timestamps or owner ids, enforce single ownership | Recorded limitation; DB-clock leases and per-replica worker ids are production-hardening follow-ups; fencing tests are at same-clock injection | [005](../adr/005-recovery-fencing.md) |
| Delayed retry jobs (`enqueue_in` + RQ scheduler) respect backoff and survive scheduler-owner failure | RQ's built-in startup-only scheduler lock had no failover (BUG-018: killing the lock owner stalled retry dispatch ~61 s until restart) and RQ floors scheduled registry timestamps to whole seconds, so a retry job could run ~44 ms before DB `available_at`, be skipped by claim, and leave the run queued with no live job (BUG-019) | Added per-worker `RetryScheduler` (1 s tick, atomically shortened 5 s lock TTL, owner-only `enqueue_scheduled_jobs`, RQ worker `with_scheduler=False`) and `ceil_schedule_time` (`enqueue_at` at whole-UTC-second ceiling >= `available_at`); unit/integration tests + chaos rerun pass | [005](../adr/005-recovery-fencing.md), `docs/bug_log.md` |
| Redis restart with queued runs: reconciliation scan re-enqueues lost jobs; RQ job id = run id is idempotent; no lost run | RQ job ids are random, not run id. Implemented `Reconciler` (5 s tick, `RECONCILE_AGE_SECONDS=30`) scanning queued runs with `available_at <= now - age` via `list_queued_before`, asking `RQQueue.pending_run_ids()` for run ids in RQ queue/scheduled registry (started jobs ignored so stale zombie jobs cannot mask lost retries), and re-enqueuing missing runs (safe under claim guard). Crash-style restart with 4 queued runs lost all queue jobs; reconciler logged 4 requeues and all 4 succeeded attempt 1 once, 26.451 s workers start to terminal (`reports/chaos.md` §1.4) | Added `service/reconciler.py`, `pending_run_ids`, `list_queued_before`, env `RECONCILE_*` (default off, compose true); reconciliation latency is ~30–35 s by design (age + tick), no job-id change | [005](../adr/005-recovery-fencing.md) |
| API p95 <= 150–200 ms target at 30–50 concurrent runs; queue wait and e2e reported; error rate and environment/limits recorded | `reports/load_test.md`: 30/50 concurrency, 0 HTTP errors, 30/30 + 50/50 succeeded; GET `/runs` p95 16.26/26.16 ms and GET `/runs/{id}` 13.61/23.27 ms met; **POST `/runs` p95 469.31/695.40 ms missed the <= 150–200 ms target**; queue wait p95 8.84/14.82 s, e2e p95 9.12/15.10 s with one sequential worker; Windows 11 Pro host + Docker Desktop WSL2 VM 16 vCPU/15.54 GiB, single API + worker, no container CPU/RAM limits, `work_seconds=0.25`, seed 42 | Target miss recorded honestly; no optimization claimed in M3, revisit POST API path in M6; environment line and limits in report | — |
| 100k-event query test: paginated history and `GET /runs?status=` p95 < 200 ms with EXPLAIN plan using indexes; index changes if needed | `reports/event_query.md`: 5,000 runs / 100,000 events (heavy run 20,000 events), 60 iterations each; all six HTTP scenarios p95 6.9–11.6 ms met (deep offset 11.61 ms vs deep cursor 6.96 ms); EXPLAIN uses `ix_run_events_run_seq` and `ix_runs_status_lease_expires`, no sequential scan; host uvicorn API + PG container over localhost TCP, no manual VACUUM ANALYZE | No schema/index migration needed; M6 follow-ups noted (redundant run_events index + optional composite run status/created index); cursor `after_seq` remains deep-page path | — |
| Durable event stream + SSE: `id: <seq>`, Last-Event-ID replay, poll 250–500 ms, `: ping`, close after terminal; history authority; cursor pagination cannot mix with offset | Implemented: 300 ms DB poll, 15 s `: ping`, Last-Event-ID replay, close on terminal, cursor `after_seq` exclusive with filtered count, offset mix 422; load run exposed terminal-drain race fixed as BUG-017 with deterministic race test; no explicit per-connection cap or slow-client load test beyond 50 streams | BUG-017 fixed; connection caps left to deployment limits (M6) | — |
| OTel trace per attempt (root on create + traceparent through RQ meta; spans incl. snapshot/tool/policy/model) and low-cardinality Prometheus + JSON logs; no `run_id`/`attempt` labels; secrets redacted | Span chain `run.create` → `queue.enqueue` → `worker.claim` → `sandbox.execute` → `worker.complete` with run/attempt attrs, RQ meta traceparent for immediate/delayed jobs, `runs.trace_id`; fallback new trace linked by `run_id` when missing. Scheduler-created cron runs have no root span or `trace_id`. `snapshot.save/restore`, `tool.call`, `policy.decision`, `model.call` spans deferred. Compose enables OTel but ships no OTLP collector/endpoint, so spans are local/dropped; tests use `InMemorySpanExporter`. Metrics implement the 10 design names with bounded allowlist (`agent_name` omitted, `outcome` added), forbidden labels absent, line bound <= 350 (sample 64); `/metrics` is API-process scrape only, worker/scheduler/reaper counters are injected/tested in-process and not separately scraped in compose. Logs use required fields + recursive secret/PII redaction; `LOG_JSON` compose true; `EV_HEARTBEAT` is reserved but heartbeat appends no `run_events` row | ADR 007 accepted with these limitations; add OTLP collector, extra spans and worker-scrape endpoint when dashboards need them (M6); `run.heartbeat` remains a timestamp/lease-only operation | [007](../adr/007-observability-standard.md), `reports/m3-observability.md` |
| `ready = db + queue + (scheduler stale?) policy`; DB down returns typed 503; Redis down degrades queue | `/health/ready` checks database + queue only (no scheduler-staleness check); DB outage chaos returned 503 `database=error, queue=ok` while `/health/live` stayed 200, API/workers kept running, readiness recovered 0.444 s after Postgres start and a new run succeeded; Redis outage returned 503 `queue=error` while live stayed 200. First degraded probe took ~4.2–4.3 s (probe latency ~3.95 s) because the check waits on the failing dependency connection attempt | Typed 503 verified; ~4 s detection latency recorded as limitation (bounded connect timeout/cached health state later); no scheduler-staleness check in M3 | — |
| Reaper/reconciler roles can run in every worker; measure contention at 50 workers; single-host compose recorded; at-least-once not exactly-once | Every worker runs guarded reaper/reconciler; chaos exercised 2 workers, load ran 1 sequential worker, so 50-worker contention is unmeasured. All benchmarks/chaos ran on one Windows 11 Pro host + Docker Desktop WSL2 VM with no container CPU/RAM limits and one sample per chaos scenario. At-least-once is documented; external side-effect compensation is out of scope | Accepted for M3; recorded in report Limitations; no production/multi-node claim; exactly-once not claimed | [005](../adr/005-recovery-fencing.md) |
