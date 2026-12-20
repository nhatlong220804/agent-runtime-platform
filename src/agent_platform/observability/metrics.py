"""Low-cardinality Prometheus metrics (M3-T11, design 003 / ADR 007).

Only bounded label values are exported: trigger types, terminal statuses, known error classes,
recovery outcomes, HTTP methods, route templates and HTTP status codes. `run_id`, `attempt` and
`tool_call_id` are forbidden label names and are never attached to a metric.
"""

from __future__ import annotations

from typing import Any

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

FORBIDDEN_LABELS = frozenset({"run_id", "attempt", "tool_call_id"})
_TRIGGERS = frozenset({"api", "cron", "webhook", "chat"})
_TERMINAL_STATUSES = frozenset({"succeeded", "failed", "timed_out", "cancelled"})
_RECOVERY_OUTCOMES = frozenset({"requeued", "failed", "cancelled"})
_METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"})
_KNOWN_ERROR_CLASSES = frozenset(
    {
        "none",
        "lease_expired",
        "stale_run_failed",
        "runner_timeout",
        "runner_permanent",
        "runner_exhausted",
        "runner_error",
        "runner_transient",
        "sandbox_oom",
        "sandbox_exit_nonzero",
        "sandbox_image_missing",
        "sandbox_failed",
        "sandbox_invalid_spec",
    }
)


def _trigger(value: str | None) -> str:
    return value if value in _TRIGGERS else "other"


def _terminal_status(value: str | None) -> str:
    return value if value in _TERMINAL_STATUSES else "other"


def _error_class(value: str | None) -> str:
    if not value:
        return "none"
    return value if value in _KNOWN_ERROR_CLASSES else "other"


def _recovery_outcome(value: str | None) -> str:
    return value if value in _RECOVERY_OUTCOMES else "other"


def _method(value: str | None) -> str:
    return value if value in _METHODS else "OTHER"


def _route(value: str | None) -> str:
    if not isinstance(value, str) or not value.startswith("/") or len(value) > 64:
        return "unmatched"
    return value


def _status(value: str | int | None) -> str:
    text = str(value)
    if len(text) == 3 and text.isdigit() and text[0] in "12345":
        return text
    return "other"


class Metrics:
    def __init__(self, registry: CollectorRegistry | None = None) -> None:
        self.registry = registry or CollectorRegistry()
        self.runs_created = Counter(
            "runs_created",
            "Runs created by trigger type.",
            ["trigger_type"],
            registry=self.registry,
        )
        self.runs_terminal = Counter(
            "runs_terminal",
            "Terminal run outcomes.",
            ["status", "error_class"],
            registry=self.registry,
        )
        self.run_duration = Histogram(
            "run_duration_seconds",
            "Run lifetime from creation to terminal state.",
            ["status"],
            buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 300.0),
            registry=self.registry,
        )
        self.queue_wait = Histogram(
            "queue_wait_seconds",
            "Wait from run creation to claim.",
            ["trigger_type"],
            buckets=(0.05, 0.25, 1.0, 5.0, 30.0, 300.0),
            registry=self.registry,
        )
        self.run_attempts = Histogram(
            "run_attempts",
            "Attempts consumed by terminal runs.",
            buckets=(1, 2, 3, 4, 5, 10),
            registry=self.registry,
        )
        self.stale_recoveries = Counter(
            "stale_recoveries",
            "Lease-expiry reaper recoveries by outcome.",
            ["outcome"],
            registry=self.registry,
        )
        self.oldest_queued_age = Gauge(
            "oldest_queued_age_seconds",
            "Age of the oldest queued run, 0 when none.",
            registry=self.registry,
        )
        self.worker_heartbeat_age = Gauge(
            "worker_heartbeat_age_seconds",
            "Age of the latest heartbeat among running runs, 0 when none.",
            registry=self.registry,
        )
        self.worker_inflight = Gauge(
            "worker_inflight_runs",
            "Runs currently in running state.",
            registry=self.registry,
        )
        self.api_request_duration = Histogram(
            "api_request_duration_seconds",
            "HTTP API request duration.",
            ["method", "route", "status"],
            buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
            registry=self.registry,
        )

    def record_run_created(self, trigger_type: str | None) -> None:
        self.runs_created.labels(trigger_type=_trigger(trigger_type)).inc()

    def record_terminal(
        self,
        *,
        status: str | None,
        error_code: str | None,
        duration_seconds: float,
        attempts: int,
    ) -> None:
        normalized_status = _terminal_status(status)
        error_class = _error_class(error_code)
        self.runs_terminal.labels(
            status=normalized_status, error_class=error_class
        ).inc()
        self.run_duration.labels(status=normalized_status).observe(
            max(0.0, float(duration_seconds))
        )
        self.run_attempts.observe(max(0, int(attempts)))

    def record_queue_wait(self, trigger_type: str | None, seconds: float) -> None:
        self.queue_wait.labels(trigger_type=_trigger(trigger_type)).observe(
            max(0.0, float(seconds))
        )

    def record_stale_recovery(self, outcome: str | None) -> None:
        self.stale_recoveries.labels(outcome=_recovery_outcome(outcome)).inc()

    def set_runtime_gauges(
        self,
        *,
        oldest_queued_age_seconds: float,
        worker_heartbeat_age_seconds: float,
        worker_inflight_runs: float,
    ) -> None:
        self.oldest_queued_age.set(max(0.0, float(oldest_queued_age_seconds)))
        self.worker_heartbeat_age.set(max(0.0, float(worker_heartbeat_age_seconds)))
        self.worker_inflight.set(max(0.0, float(worker_inflight_runs)))

    def observe_request(
        self, method: str | None, route: str | None, status: str | int | None, seconds: float
    ) -> None:
        self.api_request_duration.labels(
            method=_method(method),
            route=_route(route),
            status=_status(status),
        ).observe(max(0.0, float(seconds)))

    def render(self) -> bytes:
        return generate_latest(self.registry)


class _NoopMetrics:
    def record_run_created(self, trigger_type: str | None) -> None:
        return None

    def record_terminal(
        self,
        *,
        status: str | None,
        error_code: str | None,
        duration_seconds: float,
        attempts: int,
    ) -> None:
        return None

    def record_queue_wait(self, trigger_type: str | None, seconds: float) -> None:
        return None

    def record_stale_recovery(self, outcome: str | None) -> None:
        return None

    def set_runtime_gauges(
        self,
        *,
        oldest_queued_age_seconds: float,
        worker_heartbeat_age_seconds: float,
        worker_inflight_runs: float,
    ) -> None:
        return None

    def observe_request(
        self, method: str | None, route: str | None, status: str | int | None, seconds: float
    ) -> None:
        return None

    def render(self) -> bytes:
        return b""


_NOOP: _NoopMetrics | None = None


def noop_metrics() -> Any:
    global _NOOP
    if _NOOP is None:
        _NOOP = _NoopMetrics()
    return _NOOP
