# ADR 007 — Observability Standard: Traces per Attempt, Low-Cardinality Metrics, JSON Logs

| Field | Value |
|---|---|
| Status | accepted (M3-T17) — OTel trace chain, low-cardinality Prometheus metrics and redacted JSON logs implemented and verified; recorded limitations: API-only compose scrape, optional/no OTLP collector, cron root-span fallback, reserved `run.heartbeat` no event row |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/003-scheduler-observability-recovery.md |

## Context

The M3 milestone needs operators to diagnose queue wait, slow execution, retries and recovery. Logs alone cannot answer
"which stage of this run took how long" at 50 concurrent runs. Metrics with per-run labels would
explode Prometheus memory. The platform needs a correlation scheme that survives the queue hop
between API and worker (and resume jobs in M4).

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Structured logs only | zero dependencies | no cross-process latency breakdown; hard to aggregate | rejected as primary; logs complement traces |
| Logs + custom latency tables | full control | reinvents tracing; tooling and conventions have to be written and reviewed | rejected |
| Prometheus only | cheap dashboards/alerts | no causal story for a single run; no per-attempt span tree | rejected |
| OpenTelemetry traces + Prometheus metrics + JSON logs (chosen) | standard, correlation via context, testable with in-memory exporter | two dependencies (SDK + instrumentator); needs discipline for cardinality | chosen |
| Per-run labels in Prometheus | exact per-run charts | cardinality explosion; unbounded memory | rejected; traces/logs carry run identity |

## Decision

- **Traces:** one trace per run attempt. Root span created on run creation (API) and propagated
  through the queue job metadata (`traceparent`) to the worker; spans include `run.create`,
  `queue.enqueue`, `worker.claim`, `sandbox.execute`, `snapshot.save`, `snapshot.restore`,
  `tool.call`, `policy.decision`, `model.call`. Attributes: `run_id`, `attempt`, `agent_name`,
  `agent_version`, `trigger_type`, bounded error code. The trace id is stored on the run row for
  cross-reference. Tests use an in-memory exporter and assert span names/parent links.
- **Metrics:** Prometheus text at `/metrics`; labels restricted to low-cardinality values
  (`status`, `error_class`, `agent_name` with a small set, `trigger_type`, `route`, `method`).
  Forbidden labels: `run_id`, `attempt`, `tool_call_id`. Metrics: `runs_created_total`,
  `runs_terminal_total`, `run_duration_seconds`, `queue_wait_seconds`, `run_attempts`,
  `stale_recoveries_total`, `oldest_queued_age_seconds`, `worker_heartbeat_age_seconds`,
  `worker_inflight_runs`, `api_request_duration_seconds`, plus tool/gateway counters in M4.
- **Logs:** JSON lines with `ts`, `level`, `component`, `event`, `run_id`, `attempt`, `msg`,
  bounded `error_code`. Redaction of secrets/PII; no raw request bodies at info level.
- **Events are the source of truth** for run history; SSE reads persisted events by sequence and
  is never the authority.

## Consequences

- Positive: one run can be followed across API, queue, worker, sandbox and tool calls; metrics
  stay cheap; tests can assert traces exist without a collector.
- Negative (accepted trade-off): trace context has to be carried through RQ job meta; if lost, the
  worker starts a new trace linked only by `run_id` attribute (documented fallback).
- Negative: an OTel collector is optional; without OTLP endpoint, spans go to console/in-memory
  exporter only.
- Harder later: tail sampling or long-term storage is out of scope.

## Revisit trigger

Reopen if trace volume in load tests causes measurable API latency, if a real collector is needed
for the demo (add OTLP endpoint in compose profile), or if metrics cardinality exceeds the
recorded expected line count in tests.

## Spec vs reality

Filled at M3-T17 after telemetry tests, load run and chaos runs.

| Spec said | Reality was |
|---|---|
| One trace per attempt: root span on run creation, propagated via RQ job metadata `traceparent`; spans `run.create`, `queue.enqueue`, `worker.claim`, `sandbox.execute`, `snapshot.save`, `snapshot.restore`, `tool.call`, `policy.decision`, `model.call`; attributes and `runs.trace_id` | Implemented spans are `run.create` → `queue.enqueue` (API/webhook routes) → `worker.claim` → `sandbox.execute` → `worker.complete` (worker, with `run_id`/`attempt`/agent/trigger/outcome attributes); RQ job meta carries traceparent for immediate and delayed jobs; `runs.trace_id` stored via migration 0004; in-memory exporter tests assert parent links and fallback new trace linked by `run_id`. Separate `snapshot.save/restore`, `tool.call`, `policy.decision`, `model.call` spans are deferred to M4+; scheduler-created cron runs have no root span or `trace_id`, so the worker starts a new trace linked by `run_id` |
| OTLP export with a collector; without endpoint spans go to console/in-memory only | Compose sets `OTEL_ENABLED=true` but no OTLP endpoint/collector ships, so spans are local/dropped in compose; span assertions rely on `InMemorySpanExporter` tests; adding a collector remains an M6 option |
| Prometheus metrics with labels restricted to `status`, `error_class`, `agent_name` (small set), `trigger_type`, `route`, `method`; forbidden `run_id`, `attempt`, `tool_call_id`; 10 named metrics | Implemented the 10 design metrics with bounded label allowlists (`trigger_type`, `status`, `error_class`, `outcome`, `method`, `route`); `agent_name` was deliberately left out to avoid an open-ended label set, while `outcome` was added; unknown values collapse to `other`/`unmatched`; forbidden labels absent; exposition test bounds line count ≤ 350 (sample 64 lines) |
| `/metrics` scrape includes worker/scheduler/reaper counters | `/metrics` is served by the API process; worker/scheduler/reaper counters are wired through injectable `Metrics` and tested in-process, but the compose single API scrape does not separately collect worker-process counters (recorded limitation; revisit with multi-process/worker scrape in M6) |
| Runtime gauges for oldest queued age, latest running heartbeat, inflight count | Implemented as repo queries (`oldest_queued_at`, `latest_running_heartbeat_at`, `count_running`) evaluated at scrape time, with PG + memory repo tests |
| JSON logs with required fields; redact secrets/PII; no raw input/body at info; `run.heartbeat` in taxonomy | Implemented `JsonFormatter`/`configure_json_logging` (required fields `ts`/`level`/`component`/`event`/`run_id`/`attempt`/`msg`/`error_code`), recursive redaction of sensitive keys and bearer/basic/key=value/email, `LOG_JSON` compose true/default false (worker always JSON); `EV_HEARTBEAT` is reserved in `TAXONOMY_EVENTS` but heartbeat only updates timestamps/leases and appends no `run_events` row (documented) |
| Events are source of truth; SSE reads persisted events by sequence, never authority | Implemented DB-backed history + SSE polling (300 ms, 15 s ping, Last-Event-ID replay, close on terminal); load run exposed a terminal-drain race fixed as BUG-017 with deterministic regression test; SSE is not required for correctness and history remains authority |
