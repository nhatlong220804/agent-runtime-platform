# M3 — Triggers, Observability and Crash Recovery

| Field | Value |
|---|---|
| Status | not started; depends on M1/M2 |
| Milestone | M3 of 6 |
| Objective | Operate runs across triggers and prove queue wait, failure visibility and recovery using real services |
| Dependencies | M1 + M2 gates passed |
| Design | [003-scheduler-observability-recovery.md](../design/003-scheduler-observability-recovery.md) |
| ADRs | [004-trigger-identity-and-schedule](../adr/004-trigger-identity-and-schedule.md), [005-recovery-fencing](../adr/005-recovery-fencing.md), [007-observability-standard](../adr/007-observability-standard.md) |
| Reports | `reports/load_test.md`, `reports/chaos.md`, `reports/event_query.md`, `reports/m3-observability.md` (all not started) |
| Effort | 6-9 focused sessions; load/chaos harnesses written before measuring |

## 1. Why this slice, and which JD project it maps to

JD intern project C: *"a run status view that shows which agent runs are blocked, failed or
healthy, with a link to each run's detailed activity log, backed by an API and automated tests."*
The JD also names concurrency, Linux operations, metrics/tracing/logging, and production-quality
tests. M3 builds the data and operational truth that the M5 console will read: a persisted event
stream, distinct states, and a recovery protocol that survives a killed worker.

A run status view is only valuable if an operator can tell apart queued, blocked, failed, timed
out and stuck work and inspect the activity quickly. That is a backend-observability milestone
before it is a UI milestone.

## 2. Scope

**In scope**

- Cron scheduler, API trigger and authenticated webhook trigger on the same run contract;
  `chat` as a thin API variant with `trigger_type='chat'`.
- Trigger identity and deduplication: deterministic `trigger_key` with unique index; scheduler
  overlap guard (advisory lock); missed-slot policy documented (skip + warn).
- Structured JSON logs, consistent event taxonomy, trace/run/job correlation.
- SSE stream for run events with `Last-Event-ID` replay and bounded polling; paginated history
  by `after_seq`.
- Heartbeats, lease expiry, per-attempt fencing token and the reaper; recovery from a killed worker.
- OpenTelemetry traces per attempt (propagated through queue metadata) + Prometheus metrics
  (low cardinality) + OpenAPI-visible `/metrics`.
- Load test at 30-50 concurrent runs; 100k-event seeded query test with `EXPLAIN ANALYZE`.
- Chaos scripts: worker kill mid-run; zombie-writer rejection; Redis restart; duplicate scheduler;
  database outage/readiness.
- Reports: `load_test.md`, `chaos.md`, `event_query.md`, `m3-observability.md`.

**Out of scope**

- Distributed multi-region scheduling, exactly-once external side effects, long-term telemetry
  storage, auto-remediation, a full identity provider.
- Real tool/model calls (M4); console UI (M5); Kubernetes (M6).
- Making SSE the source of truth or part of correctness.

## 3. Deliverables

| Deliverable | Path | Done when |
|---|---|---|
| Schedules + triggers | `src/agent_platform/scheduler/`, `api/webhooks.py` | cron/API/webhook/chat create runs through the same contract; dedup proven |
| Recovery fencing | migration + worker claim/heartbeat/reaper | zombie worker cannot write; reaper requeues or fails by policy; events emitted |
| SSE + cursor pagination | `api/events.py` | replay from `Last-Event-ID`; order by `seq`; closes after terminal |
| Observability | `src/agent_platform/observability/` | spans exist per attempt (in-memory exporter test); metrics endpoint; JSON logs with run_id/attempt |
| Load harness | `scripts/load_test.py` | 30-50 concurrent runs; raw JSON + markdown summary |
| Event seed + query bench | `scripts/seed_events.py`, `scripts/bench_event_query.py` | 100k events seeded; p50/p95 and EXPLAIN plan recorded |
| Chaos harness | `scripts/chaos_*.py` / `scripts/chaos.ps1` | kill/restart/duplicate/outage scenarios with raw timelines |
| Reports | `reports/load_test.md`, `chaos.md`, `event_query.md`, `m3-observability.md` | each complete with environment, commands, measured/worse/decision/next |

## 4. Task breakdown

| ID | Slice | Task | Done when |
|---|---|---|---|
| M3-T01 | S1 Triggers | Migration: `trigger_type`, `trigger_key` unique partial index, `schedule_id`, `schedules` table | upgrade/downgrade clean on PG; unique constraint tested |
| M3-T02 | S1 Triggers | Scheduler loop with `pg_try_advisory_lock` + due-select `FOR UPDATE SKIP LOCKED` + slot → `trigger_key` | two scheduler instances → one run per slot |
| M3-T03 | S1 Triggers | Cron expression eval in IANA timezone + DST tests; missed-slot skip + warning log | DST duplicate hour = 2 slots; skipped hour = 0 runs + warning |
| M3-T04 | S1 Triggers | Webhook endpoint: HMAC-SHA256, timestamp skew ≤ 300 s, constant-time compare, `X-Delivery-Id` dedupe | bad signature 401; replay 200; unknown source 404; skew 401 |
| M3-T05 | S1 Triggers | `/schedules` CRUD (create/list/patch enable) + validation; `trigger_type=chat` path on `POST /runs` | contract tests |
| M3-T06 | S2 Events | Cursor pagination `after_seq` + `limit`; SSE endpoint with `Last-Event-ID` replay + 300 ms DB poll + `: ping` heartbeat; stream closes on terminal | SSE reconnect test: no skips, no duplicates; order by seq |
| M3-T07 | S3 Recovery | Lease columns + claim mints `attempt_token`; heartbeat every 5 s guarded by token; lease TTL 30 s | stale attempt heartbeat/complete affects 0 rows |
| M3-T08 | S3 Recovery | Reaper: expired lease + grace → requeue with backoff or fail; cancel-requested case; events `run.recovered`/`run.retry_scheduled` | tests for each recovery branch; recovery guard cannot double-run |
| M3-T09 | S3 Recovery | Zombie worker handling: finish attempt after token lost → log `stale_worker_rejected`, no terminal event | integration test with two workers |
| M3-T10 | S4 Observability | OTel SDK setup; root span on create; `traceparent` in RQ job metadata; spans for claim/execute/complete; in-memory exporter test | span-tree test asserts names + parent link + `run_id`/`attempt` attributes |
| M3-T11 | S4 Observability | Prometheus metrics (names in design; forbidden labels test) + `/metrics`; request-latency middleware | metrics scrape test; no `run_id` label; expected line count bound |
| M3-T12 | S4 Observability | JSON logs with redaction; event taxonomy check (every transition emits expected event type) | log sample; event-type test over a scripted run |
| M3-T13 | S5 Load | Harness + run at 30 and 50 concurrent; record API p50/p95/p99, queue wait, e2e run time, errors, CPU/RAM limits | `reports/load_test.md` complete; raw JSON kept |
| M3-T14 | S5 Query | Seed 100k events across runs; bench `GET /runs/{id}/events` and `GET /runs?status=`; EXPLAIN ANALYZE; index changes if needed | p95 < 200 ms target; plan uses indexes; report written |
| M3-T15 | S6 Chaos | Worker kill mid-run → recovery time from raw timestamps; zombie immunity asserted | `reports/chaos.md`; recovery < 60 s target or measured value recorded |
| M3-T16 | S6 Chaos | Redis restart; duplicate scheduler; DB outage readiness | all documented expected/actual; no lost run, no extra cron run |
| M3-T17 | S6 Close | Reports index + ADR 004/005/007 accepted + Spec vs reality | docs consistent with measured behaviour |

## 5. Contracts and invariants (summary)

```text
POST /schedules   GET /schedules   PATCH /schedules/{id}
POST /webhooks/{source}   (X-Signature: sha256=...  X-Timestamp  X-Delivery-Id?)
GET  /runs/{id}/events?after_seq=&limit=          ascending seq, after_seq exclusive
GET  /runs/{id}/events/stream                     text/event-stream; Last-Event-ID replay; ends on terminal
GET  /metrics                                      Prometheus text, low-cardinality labels only
```

Recovery invariants: an old attempt cannot finish or heartbeat after a newer attempt owns the
run; a worker crash never produces success without a terminal executor result; requeue count is
bounded and visible; Redis restart does not erase durable run history; SSE is a presentation
stream, not the source of truth; identical external trigger deliveries produce one logical run
under the documented scope. Lease times are computed from the database clock, not worker clocks.

## 6. Test matrix (by layer)

| Layer | Cases |
|---|---|
| Unit | cron slot math incl. DST; trigger-key determinism; HMAC verify; state transitions; backoff; event taxonomy mapping |
| API/contract | schedules CRUD; webhook 401/404/200/201; SSE replay and close; cursor pagination; metric endpoint shape |
| Integration (real PG/Redis) | scheduler overlap (two instances); duplicate webhook; claim race; zombie worker rejection; reaper branches; Redis reconciliation |
| Load | 30-50 concurrent runs; p95/p99; queue wait; error rate; resource limits recorded |
| Query | 100k events; filtered list; deep offset vs cursor; EXPLAIN plan |
| Chaos | worker kill; Redis restart; duplicate scheduler; DB outage readiness; poison run reaches attempt limit |

Correctness tests use a controlled clock; wall-clock is used only in measured load/chaos runs.
No timing sleep in unit tests.

## 7. Acceptance gate

- [ ] all triggers share lifecycle and idempotency rules;
- [ ] run status/detail API and SSE provide ordered, useful diagnostic information;
- [ ] structured logs/traces/metrics are connected without secret leakage or label explosion;
- [ ] worker-kill recovery demonstrated with attempt fencing and raw timings;
- [ ] 30-50 concurrent-run load report has p95, error rate, environment and limits;
- [ ] 100k-event query performance and indexing are measured;
- [ ] Redis restart and duplicate scheduler behaviour are documented;
- [ ] M1/M2 regressions remain green.

## 8. Evidence to publish

One trace export (span tree + attributes); event sample showing ordered history and SSE frames;
metric list with labels; load table with environment line; `EXPLAIN ANALYZE` plan for the event
query; chaos timelines (kill epoch → reaper epoch → next attempt → terminal); explicit statements
on at-least-once execution and side-effect limitations; recovery formula (grace, TTL, backoff).

## 9. NVIDIA reviewer lens

| They will check | Passing looks like | What fails review |
|---|---|---|
| Fencing vs stale timestamps | every write guards `attempt_token`; zombie test proves zero rows | "if updated_at is old, requeue" only |
| Exactly-once claims | README says at-least-once, explains consequences | "guaranteed exactly once" in docs |
| Trigger dedup | deterministic `trigger_key` + unique index; scheduler lock; webhook HMAC + delivery id | in-memory seen-set; cron fires twice with two schedulers |
| Event sourcing | events persisted before emission; SSE replays from DB by seq | SSE built from in-process pubsub |
| Metrics hygiene | low-cardinality labels; forbidden-label test | `run_id` as Prometheus label |
| Recovery measurement | raw kill/recover timestamps, method, target vs actual | "recovery is fast" with no number |
| Load honesty | environment, concurrency, workload, limits, errors reported | p95 from a laptop run while describing it as production |
| Determinism in tests | clock injection; no sleep; load/chaos separate from CI correctness | flakes on CI |

**Design-review questions:** why can't exactly-once be promised from PostgreSQL + Redis alone; why
does heartbeating need fencing, not merely a stale timestamp; how does SSE reconnect without
skipping or duplicating authoritative events; which metrics diagnose queue backup versus slow
agent execution; what would you do after three recoveries of the same poison run.

## 10. Risks & mitigations

| Risk | Mitigation | Early signal |
|---|---|---|
| Flaky wall-clock tests | fake clock in correctness; load/chaos separate | passes only on retry |
| Reaper double-recovers | guarded updates + property test | `recovery_count > attempts` |
| Redis at-least-once duplicates | claim only from `queued` with row guard | duplicate claim logs |
| Trace context lost through RQ | `traceparent` in job metadata; fallback linked by `run_id` | parentless spans |
| Metrics cardinality | label allowlist test; forbidden labels | `/metrics` line count > expected |
| Load test environment noise | record CPU/RAM limits, worker count; fixed data sizes | p95 swings > 2× between runs |
| Scope creep into auth/identity | webhook HMAC only; identity platform is non-goal | PR mentions OAuth/SSO |

## 11. Interview prompts

1. Why exactly-once execution cannot be promised from PostgreSQL + Redis alone?
2. Why does heartbeating require fencing, not merely a stale timestamp?
3. How does SSE reconnect without skipping or duplicating authoritative events?
4. Which metrics diagnose queue backup versus slow agent execution?
5. What would you do after three recoveries of the same poison run?

Outlines in [`docs/INTERVIEW_PREP.md`](../INTERVIEW_PREP.md) §M3.

## 12. Hand-off to M4

- Blocked status and approval events: M4 will add `run → blocked` transition and resume jobs.
  The state machine must already reserve `blocked` and reject illegal transitions.
- Tool/metric spans: OTel metric namespace and span naming convention must accept `tool.call`
  and `policy.decision` spans without redefining labels.
- Gateway will use the same attempt-token guard for tool-call ownership; confirm reaper does not
  requeue a blocked run whose approval is still pending (blocked runs have no lease).
