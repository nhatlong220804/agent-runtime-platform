from __future__ import annotations

import re

from prometheus_client import CollectorRegistry

from agent_platform.observability.metrics import Metrics

FORBIDDEN_LABELS = {"run_id", "attempt", "tool_call_id"}
ALLOWED_LABELS = {
    "trigger_type",
    "status",
    "error_class",
    "outcome",
    "method",
    "route",
    "le",
}
MAX_METRICS_LINES = 350


def label_names(text: str) -> set[str]:
    names: set[str] = set()
    for block in re.findall(r"\{([^}]*)\}", text):
        names.update(re.findall(r"([a-zA-Z_][a-zA-Z0-9_]*)=\"", block))
    return names


def non_comment_lines(text: str) -> list[str]:
    return [
        line
        for line in text.splitlines()
        if line.strip() and not line.startswith("#")
    ]


def test_metrics_exposition_has_design_names_and_low_cardinality_labels():
    metrics = Metrics(registry=CollectorRegistry())
    metrics.record_run_created("api")
    metrics.record_run_created("cron")
    metrics.record_run_created("webhook")
    metrics.record_run_created("chat")
    metrics.record_terminal(
        status="succeeded", error_code=None, duration_seconds=1.2, attempts=1
    )
    metrics.record_terminal(
        status="failed", error_code="lease_expired", duration_seconds=3.0, attempts=2
    )
    metrics.record_queue_wait("api", 0.4)
    metrics.record_stale_recovery("requeued")
    metrics.record_stale_recovery("failed")
    metrics.record_stale_recovery("cancelled")
    metrics.set_runtime_gauges(
        oldest_queued_age_seconds=5.0,
        worker_heartbeat_age_seconds=2.0,
        worker_inflight_runs=1.0,
    )
    metrics.observe_request("GET", "/runs", "200", 0.05)
    text = metrics.render().decode("utf-8")

    for name in (
        "runs_created_total",
        "runs_terminal_total",
        "run_duration_seconds_bucket",
        "run_duration_seconds_count",
        "queue_wait_seconds_bucket",
        "run_attempts_bucket",
        "stale_recoveries_total",
        "oldest_queued_age_seconds",
        "worker_heartbeat_age_seconds",
        "worker_inflight_runs",
        "api_request_duration_seconds_bucket",
        "api_request_duration_seconds_count",
    ):
        assert name in text, name

    names = label_names(text)
    assert not (names & FORBIDDEN_LABELS)
    assert names <= ALLOWED_LABELS
    assert "run_id" not in text and "tool_call_id" not in text

    lines = non_comment_lines(text)
    assert len(lines) <= MAX_METRICS_LINES


def test_unbounded_values_collapse_to_other_in_labels():
    metrics = Metrics(registry=CollectorRegistry())
    for index in range(50):
        metrics.record_run_created(f"custom-trigger-{index}")
        metrics.record_terminal(
            status="failed",
            error_code=f"custom-error-{index}",
            duration_seconds=1.0,
            attempts=1,
        )
    text = metrics.render().decode("utf-8")
    assert 'trigger_type="other"' in text
    assert 'error_class="other"' in text
    assert "custom-trigger-" not in text
    assert "custom-error-" not in text
    assert len(non_comment_lines(text)) <= MAX_METRICS_LINES
