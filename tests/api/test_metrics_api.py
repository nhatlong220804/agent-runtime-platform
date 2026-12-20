from __future__ import annotations

import re

import pytest
from conftest import run_payload
from fastapi.testclient import TestClient
from prometheus_client import CollectorRegistry

from agent_platform.api.app import create_app
from agent_platform.observability.metrics import Metrics
from agent_platform.worker.worker import Worker

FORBIDDEN_LABELS = {"run_id", "attempt", "tool_call_id"}
ALLOWED_LABELS = {"trigger_type", "status", "error_class", "outcome", "method", "route", "le"}
MAX_METRICS_LINES = 350


def label_names(text: str) -> set[str]:
    names: set[str] = set()
    for block in re.findall(r"\{([^}]*)\}", text):
        names.update(re.findall(r"([a-zA-Z_][a-zA-Z0-9_]*)=\"", block))
    return names


def non_comment_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.strip() and not line.startswith("#")]


@pytest.fixture
def menv(test_settings, clock, repo, queue):
    metrics = Metrics(registry=CollectorRegistry())
    app = create_app(
        settings=test_settings,
        repository=repo,
        queue=queue,
        clock=clock,
        metrics=metrics,
    )
    client = TestClient(app)
    return {
        "app": app,
        "client": client,
        "repo": repo,
        "queue": queue,
        "clock": clock,
        "settings": test_settings,
        "metrics": metrics,
    }


def test_metrics_scrape_reports_run_lifecycle_and_request_latency(menv):
    client = menv["client"]
    created = client.post(
        "/runs", json=run_payload(), headers={"Idempotency-Key": "key-metrics-0001"}
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]
    worker = Worker(
        menv["repo"],
        menv["clock"],
        menv["settings"],
        metrics=menv["metrics"],
    )
    assert worker.process_run(run_id).outcome == "succeeded"
    assert client.get("/health/live").status_code == 200

    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    text = resp.text

    assert 'runs_created_total{trigger_type="api"} 1.0' in text
    assert 'runs_terminal_total{error_class="none",status="succeeded"} 1.0' in text
    assert 'run_duration_seconds_count{status="succeeded"} 1.0' in text
    assert 'queue_wait_seconds_count{trigger_type="api"} 1.0' in text
    assert "run_attempts_count 1.0" in text
    assert "worker_inflight_runs 0.0" in text
    assert "oldest_queued_age_seconds 0.0" in text
    assert "worker_heartbeat_age_seconds 0.0" in text
    assert 'route="/health/live"' in text
    assert 'method="GET"' in text
    assert 'status="200"' in text
    assert "api_request_duration_seconds_count" in text
    assert run_id not in text

    names = label_names(text)
    assert not (names & FORBIDDEN_LABELS)
    assert names <= ALLOWED_LABELS
    assert "run_id" not in text and "tool_call_id" not in text
    assert len(non_comment_lines(text)) <= MAX_METRICS_LINES


def test_metrics_runtime_gauges_reflect_queue_and_running(menv):
    client = menv["client"]
    clock = menv["clock"]
    first = client.post(
        "/runs", json=run_payload(), headers={"Idempotency-Key": "key-metrics-g1"}
    ).json()
    clock.advance(5)
    text = client.get("/metrics").text
    assert "oldest_queued_age_seconds 5.0" in text
    assert "worker_inflight_runs 0.0" in text

    claimed = menv["app"].state.service.claim(first["id"])
    assert claimed is not None
    clock.advance(3)
    text = client.get("/metrics").text
    assert "oldest_queued_age_seconds 0.0" in text
    assert "worker_inflight_runs 1.0" in text
    assert "worker_heartbeat_age_seconds 3.0" in text


def test_metrics_unknown_routes_are_bounded_and_endpoint_in_openapi(menv):
    client = menv["client"]
    for _ in range(5):
        assert client.get("/does-not-exist/abc123").status_code == 404
    text = client.get("/metrics").text
    assert "/does-not-exist" not in text
    assert 'route="unmatched"' in text
    assert len(non_comment_lines(text)) <= MAX_METRICS_LINES

    schema = menv["app"].openapi()
    assert "/metrics" in schema["paths"]
    assert "get" in schema["paths"]["/metrics"]
