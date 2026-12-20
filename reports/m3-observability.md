# m3-observability

| Field | Value |
|---|---|
| Report | `m3-observability` |
| Milestone | M3 — Triggers, Observability and Crash Recovery |
| Status | complete — telemetry sanity measured (M3-T10..T12) |
| Date | 2026-12-20 |
| Question | Do traces per attempt, low-cardinality metrics and JSON logs correlate correctly? |
| Design | [docs/design/003-scheduler-observability-recovery.md](../docs/design/003-scheduler-observability-recovery.md), [ADR 007](../docs/adr/007-observability-standard.md) |
| Reproduce | `pytest tests/unit/test_tracing.py tests/unit/test_metrics.py tests/unit/test_logs.py tests/unit/test_event_taxonomy.py tests/api/test_metrics_api.py tests/api/test_events_api.py`; `pytest -m integration tests/integration/test_redis_rq.py tests/integration/test_postgres_repository.py` (PostgreSQL 16 + Redis 7) |
| Environment | Windows 11 Pro, Python 3.12.10, local temporary PostgreSQL 16-alpine + Redis 7-alpine containers and Docker Desktop WSL2 sandbox; CI is GitHub Actions `ubuntu-latest` Python 3.12. Observability evidence is from in-memory exporters/registries and test logs, not a long-lived collector or Prometheus server. |

## Measured

### Traces (OTel SDK, M3-T10)

In-memory exporter span tree for one API-created run completed through a worker (all five spans share
one trace id; each parent link is `span_id` of the previous span):

```text
run.create        parent=None                trace_id=b54221af3c1bb2ed4604b9e3a786702e  span_id=9c33111d5fb0d233
  attrs: agent_name=echo, agent_version=0.1.0, trigger_type=api, run_id=e7ac12b7-...
queue.enqueue     parent=run.create          trace_id=b54221af...  span_id=50ae791f17810db6
  attrs: run_id=e7ac12b7-...
worker.claim      parent=queue.enqueue       trace_id=b54221af...  span_id=2cdc82d21ee2c5bf
  attrs: run_id=e7ac12b7-..., attempt=1, agent_name=echo, agent_version=0.1.0, trigger_type=api
sandbox.execute   parent=worker.claim        trace_id=b54221af...  span_id=e59f022939daf983
  attrs: run_id=e7ac12b7-..., attempt=1, agent_name=echo, agent_version=0.1.0, trigger_type=api
worker.complete   parent=sandbox.execute     trace_id=b54221af...  span_id=2ad5822a1e28dde8
  attrs: run_id=e7ac12b7-..., attempt=1, ..., outcome=succeeded
```

- `traceparent` propagation through RQ job metadata: real Redis/RQ integration tests assert
  `job.meta["traceparent"]` equals the active W3C traceparent for both immediate `enqueue` and
  delayed `enqueue(..., delay_seconds=30)` (`tests/integration/test_redis_rq.py::test_rq_job_metadata_carries_traceparent`,
  5 Redis/RQ integration tests passed). `process_run_job` reads job metadata and passes it to
  `Worker.process_run(run_id, traceparent=...)`.
- `runs.trace_id` (migration `0004_m3_trace`): the API-created run stores the `run.create` trace id
  (32 hex), equal to the response `trace_id` and root span trace id in the span-tree test.
- Fallback: without traceparent the worker still emits `worker.claim` → `sandbox.execute` →
  `worker.complete` in a new trace linked by `run_id` (and `attempt`) attributes.
- Trace id storage/round-trip is verified in SQL migration upgrade/downgrade and API creation.

### Metrics (Prometheus, M3-T11)

Metric names and label sets (all labels low-cardinality allowlists; unknown values collapse to
`other`/`unmatched`):

| Metric | Type | Labels |
|---|---|---|
| `runs_created_total` | counter | `trigger_type` |
| `runs_terminal_total` | counter | `status`, `error_class` (bounded known set else `other`) |
| `run_duration_seconds` | histogram | `status` |
| `queue_wait_seconds` | histogram | `trigger_type` |
| `run_attempts` | histogram | none (1,2,3,4,5,10 buckets) |
| `stale_recoveries_total` | counter | `outcome` (`requeued`/`failed`/`cancelled`) |
| `oldest_queued_age_seconds` | gauge | none (from DB at scrape) |
| `worker_heartbeat_age_seconds` | gauge | none (from DB at scrape) |
| `worker_inflight_runs` | gauge | none (from DB at scrape) |
| `api_request_duration_seconds` | histogram | `method`, `route` template, `status` |

Scrape sample after one API `POST /runs`, one worker success, one `GET /health/live`, then
`GET /metrics` (64 non-comment exposition lines; tests bound the exposition at <= 350 lines):

```text
runs_created_total{trigger_type="api"} 1.0
runs_terminal_total{error_class="none",status="succeeded"} 1.0
run_duration_seconds_count{status="succeeded"} 1.0
queue_wait_seconds_count{trigger_type="api"} 1.0
run_attempts_count 1.0
oldest_queued_age_seconds 0.0
worker_heartbeat_age_seconds 0.0
worker_inflight_runs 0.0
api_request_duration_seconds_count{method="POST",route="/runs",status="201"} 1.0
api_request_duration_seconds_count{method="GET",route="/health/live",status="200"} 1.0
```

- Forbidden labels: `tests/unit/test_metrics.py` and `tests/api/test_metrics_api.py` parse every
  `{...}` label block and assert none of `run_id`, `attempt`, `tool_call_id` appear; all label
  names are in the allowlist (`trigger_type`, `status`, `error_class`, `outcome`, `method`,
  `route`, plus Prometheus `le`). The run id does not appear in `/metrics` output.
- Bounded cardinality: 50 fabricated custom trigger names and custom error codes collapse to
  `other`, keeping exposition lines <= 350 (`MAX_METRICS_LINES=350`); unmatched request paths
  become `route="unmatched"` rather than raw paths.
- `GET /metrics` is plaintext Prometheus and present in OpenAPI; request-latency middleware
  records route template, method and status. Runtime gauges reflect queued age (5.0 s test),
  running count (1.0 after claim) and heartbeat age (3.0 s after 3 s clock advance).

### Event taxonomy (M3-T12)

`TAXONOMY_EVENTS` covers `run.created`, `run.queued`, `run.started`, `run.heartbeat` (reserved
taxonomy type; heartbeat updates timestamps/leases without appending an event row),
`run.retry_scheduled`, `run.succeeded`, `run.failed`, `run.timed_out`, `run.cancel_requested`,
`run.cancelled`, `run.recovered`. `tests/unit/test_event_taxonomy.py` runs scripted transitions and
asserts exact event sequences, sequential `seq` starting at 1, matching `run_id`, bounded `code`
(<= 64 chars), and at most one terminal event per run:

| Scripted scenario | Event types (`seq` 1..n) |
|---|---|
| success | `run.created`, `run.queued`, `run.started`, `run.succeeded` |
| retry then success | `run.created`, `run.queued`, `run.started`, `run.retry_scheduled`, `run.started`, `run.succeeded` |
| permanent failure | `run.created`, `run.queued`, `run.started`, `run.failed` |
| timeout | `run.created`, `run.queued`, `run.started`, `run.timed_out` |
| cancel queued | `run.created`, `run.queued`, `run.cancelled` |
| cancel running | `run.created`, `run.queued`, `run.started`, `run.cancel_requested`, `run.cancelled` |
| lease reaper recovery then success | `run.created`, `run.queued`, `run.started`, `run.recovered`, `run.retry_scheduled`, `run.started`, `run.succeeded` |
| heartbeat only | `run.created`, `run.queued`, `run.started` (no event row) |

### JSON logs with redaction (M3-T12)

Sample JSON line emitted by `JsonFormatter` for a stale-worker warning (token and authorization
values were passed in the input and are redacted; required fields are `ts`, `level`, `component`,
`event`, `run_id`, `attempt`, `msg`, `error_code`):

```json
{"ts": "2026-12-20T11:42:16.236260Z", "level": "warning", "component": "worker.sample", "event": "stale_worker_rejected", "run_id": "e7ac12b7-c910-4790-b3de-90bc1c1d8812", "attempt": 1, "msg": "stale_worker_rejected run_id=e7ac12b7-c910-4790-b3de-90bc1c1d8812 attempt=1 worker_id=worker-zombie stage=complete_timeout token=[REDACTED]", "error_code": null, "worker_id": "worker-zombie", "stage": "complete_timeout", "authorization": "[REDACTED]"}
```

- Redaction evidence: `tests/unit/test_logs.py` passes `password=hunter2`, `token=tok_abc123`,
  `email=alice@example.com`, `authorization=Bearer super.secret`, `raw_body={"password":"x"}` and
  `note=...bob@example.com password=pw2` through the formatter; asserts none of those secret/PII
  values appear in the output, `authorization`/`raw_body` become `[REDACTED]`, e-mail addresses
  become `[REDACTED_EMAIL]`, and nested header/credential fields are redacted. Required fields
  are present and `ts` parses as UTC.
- Structured extras are attached to stale-worker, scheduler dedupe/skip/enqueue-failure, reaper
  enqueue-failure/tick-failure and flag logs; `LOG_JSON` enables JSON logging for the API
  (`create_app`) and the worker entrypoint configures JSON logging unconditionally.
- `run_id`/`attempt` correlation is present in structured log extras and spans; tests show
  `stale_worker_rejected` carrying run id and attempt 1 from the two-worker zombie scenario.

## Gate checklist (from milestone doc)

- [x] structured logs/traces/metrics connected without secret leakage or label explosion — span
  tree + RQ traceparent + `runs.trace_id`; 10 bounded metric names + `/metrics` scrape (sample 64
  lines, <=350 test bound, forbidden labels absent); JSON log sample redacted and required fields
  verified; taxonomy scripted sequences verified.
- [x] SSE reconnect replays by seq without skips/duplicates; SSE is not source of truth —
  `tests/unit/test_events_sse.py`, `tests/api/test_events_api.py`: cursor pages `[2,3]+[4]` and
  `Last-Event-ID: 2` reconnect `[1,2,3,4]` with no gaps/duplicates, terminal stream closes, and
  events are read from persisted `run_events` by `seq`.

## Worse than expected

- **API-only `/metrics` scrape in compose.** `/metrics` is served by the API process. Worker,
  scheduler and reaper metrics are wired through the injectable `Metrics` object and shared in
  tests, while a compose stack scraping only the API does not separately collect worker-process
  counters. DB-derived gauges (`oldest_queued_age_seconds`, `worker_inflight_runs`,
  `worker_heartbeat_age_seconds`) still reflect global run state.
- **Cooperative heartbeat checkpoints.** Heartbeats run at runner checkpoints (`EchoRunner`
  loop); a blocking sandbox command does not heartbeat mid-execution. A run executing longer than
  the lease TTL (30 s) can be reaped and its late finish rejected as a stale writer (at-least-once
  semantics); this is recorded as a follow-up rather than a measured failure in this report.
- **Lease timestamps use the injectable clock.** `SystemClock` in production and `FakeClock` in
  tests drive lease expiry rather than SQL `now()`; worker-vs-DB clock skew has no measured bound
  in this milestone.
- **No collector/Prometheus server in CI.** Traces are verified with `InMemorySpanExporter` and
  dropped without an OTLP endpoint; metrics are verified by scraping the API `/metrics` endpoint
  directly, not by a running Prometheus server or Grafana dashboard.

## Decision

Accept the M3 telemetry slice as complete for the milestone: trace propagation, metric label
hygiene, taxonomy sequences and log redaction are covered by tests and reproducible commands.
ADR 004/005/007 acceptance and M3 gate close remain with M3-T17; the limitations above are carried
into the M3 Spec vs reality and M6 operational work (per-process metric scraping, long-run
heartbeat delivery, clock-skew policy).

## Next

1. M3-T13/T14 — run the load harness (30/50 concurrent) and 100k-event/EXPLAIN query benchmark,
   recording raw JSON and reports.
2. M3-T15..T17 — execute chaos scenarios (worker kill, Redis restart, duplicate scheduler, DB
   outage), complete ADR 004/005/007 acceptance + Spec vs reality, and close the M3 gate.
3. M6 follow-up — add a Prometheus scrape topology covering API and worker/scheduler/reaper
   processes, and decide on DB-clock lease expressions if skew matters in deployment.

## Limitations

This report establishes correctness of telemetry wiring, label hygiene and redaction via
deterministic tests and a local scrape sample; it does not claim production observability
throughput, long-term retention, dashboard availability, or absence of all possible PII in
arbitrary payloads. Log redaction covers known sensitive keys, bearer/basic credentials,
`key=value` secrets and e-mail addresses, not free-form PII embedded in arbitrary prose.
