# ADR 007 — Observability Standard: Traces per Attempt, Low-Cardinality Metrics, JSON Logs

| Field | Value |
|---|---|
| Status | proposed (accepted at M3 start; not implemented) |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/003-scheduler-observability-recovery.md |

## Context

The JD lists metrics, tracing and logging tools as a way to stand out and the M3 milestone needs
operators to diagnose queue wait, slow execution, retries and recovery. Logs alone cannot answer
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

Not implemented yet. Fill after M3.
