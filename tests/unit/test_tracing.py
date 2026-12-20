from __future__ import annotations

import types

import pytest
from conftest import run_payload
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from agent_platform.api.app import create_app
from agent_platform.observability.tracing import (
    create_tracing,
    current_traceparent,
    extract_traceparent,
)
from agent_platform.service.runs import RunService
from agent_platform.worker.jobs import current_job_traceparent
from agent_platform.worker.worker import Worker


class CapturingQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, float]] = []
        self.traceparents: list[str | None] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append((run_id, delay_seconds))
        self.traceparents.append(current_traceparent())

    def ping(self) -> bool:
        return True


@pytest.fixture
def traced():
    exporter = InMemorySpanExporter()
    tracing = create_tracing(exporter=exporter)
    yield tracing, exporter
    tracing.shutdown()


def spans_by_name(exporter) -> dict:
    return {span.name: span for span in exporter.get_finished_spans()}


def test_span_tree_run_create_enqueue_claim_execute_complete(
    traced, test_settings, clock, repo
):
    tracing, exporter = traced
    queue = CapturingQueue()
    app = create_app(
        settings=test_settings,
        repository=repo,
        queue=queue,
        clock=clock,
        tracing=tracing,
    )
    client = TestClient(app)
    resp = client.post(
        "/runs", json=run_payload(), headers={"Idempotency-Key": "key-trace-0001"}
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert len(body["trace_id"]) == 32
    assert queue.traceparents and queue.traceparents[0] is not None

    worker = Worker(repo, clock, test_settings, tracing=tracing)
    outcome = worker.process_run(body["id"], traceparent=queue.traceparents[0])
    assert outcome.outcome == "succeeded"

    spans = spans_by_name(exporter)
    assert set(spans) == {
        "run.create",
        "queue.enqueue",
        "worker.claim",
        "sandbox.execute",
        "worker.complete",
    }
    root = spans["run.create"]
    enqueue = spans["queue.enqueue"]
    claim = spans["worker.claim"]
    execute = spans["sandbox.execute"]
    complete = spans["worker.complete"]

    assert root.parent is None
    assert enqueue.parent is not None
    assert enqueue.parent.span_id == root.context.span_id
    assert enqueue.context.trace_id == root.context.trace_id
    assert claim.parent is not None and claim.parent.span_id == enqueue.context.span_id
    assert claim.context.trace_id == root.context.trace_id
    assert execute.parent is not None and execute.parent.span_id == claim.context.span_id
    assert execute.context.trace_id == root.context.trace_id
    assert complete.parent is not None and complete.parent.span_id == execute.context.span_id
    assert complete.context.trace_id == root.context.trace_id

    assert root.attributes["run_id"] == body["id"]
    assert root.attributes["agent_name"] == "echo"
    assert root.attributes["agent_version"] == "0.1.0"
    assert root.attributes["trigger_type"] == "api"
    assert enqueue.attributes["run_id"] == body["id"]
    for span in (claim, execute, complete):
        assert span.attributes["run_id"] == body["id"]
        assert span.attributes["attempt"] == 1
    assert complete.attributes["outcome"] == "succeeded"
    assert body["trace_id"] == f"{root.context.trace_id:032x}"
    assert repo.get_run(body["id"]).trace_id == body["trace_id"]


def test_worker_without_traceparent_starts_linked_new_trace(traced, test_settings, clock, repo):
    tracing, exporter = traced
    service = RunService(repo, clock, test_settings)
    run = service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hello"},
        idempotency_key="key-trace-fallback",
        timeout_seconds=30,
        max_attempts=3,
    ).run
    worker = Worker(repo, clock, test_settings, tracing=tracing)
    assert worker.process_run(run.id).outcome == "succeeded"

    spans = spans_by_name(exporter)
    assert set(spans) == {"worker.claim", "sandbox.execute", "worker.complete"}
    claim = spans["worker.claim"]
    execute = spans["sandbox.execute"]
    complete = spans["worker.complete"]
    assert claim.parent is None
    assert execute.parent is not None and execute.parent.span_id == claim.context.span_id
    assert complete.parent is not None and complete.parent.span_id == execute.context.span_id
    assert len({s.context.trace_id for s in (claim, execute, complete)}) == 1
    for span in (claim, execute, complete):
        assert span.attributes["run_id"] == run.id
        assert span.attributes["attempt"] == 1


def test_traceparent_roundtrip_and_invalid_values(traced):
    tracing, _ = traced
    with tracing.span("root") as root:
        traceparent = current_traceparent()
        trace_id = tracing.current_trace_id()
        assert traceparent is not None and trace_id == f"{root.get_span_context().trace_id:032x}"
        extracted = extract_traceparent(traceparent)
        assert extracted is not None
        with tracing.span("child", context=extracted) as child:
            assert child.get_span_context().trace_id == root.get_span_context().trace_id
            assert child.parent is not None
            assert child.parent.span_id == root.get_span_context().span_id
    assert extract_traceparent(None) is None
    assert extract_traceparent("garbage") is None
    assert current_traceparent() is None


def test_current_job_traceparent_reads_rq_job_meta(monkeypatch):
    import rq

    monkeypatch.setattr(rq, "get_current_job", lambda: None)
    assert current_job_traceparent() is None

    tp = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
    monkeypatch.setattr(
        rq, "get_current_job", lambda: types.SimpleNamespace(meta={"traceparent": tp})
    )
    assert current_job_traceparent() == tp

    monkeypatch.setattr(rq, "get_current_job", lambda: types.SimpleNamespace(meta={}))
    assert current_job_traceparent() is None

    monkeypatch.setattr(
        rq, "get_current_job", lambda: types.SimpleNamespace(meta={"traceparent": 123})
    )
    assert current_job_traceparent() is None
