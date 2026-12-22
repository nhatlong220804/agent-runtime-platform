"""Integration tests against a real Redis 7 + RQ worker and real PostgreSQL.

The worker job entry point (`process_run_job`) reads DATABASE_URL / REDIS_URL from the
environment, exactly like the compose worker.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import uuid
from dataclasses import replace

import pytest
import redis as redis_lib
from rq import SimpleWorker
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import SystemClock
from agent_platform.domain.status import RunStatus
from agent_platform.sandbox.contract import SandboxResult
from agent_platform.sandbox.docker import DockerSandboxRunner
from agent_platform.service.queue import RQQueue
from agent_platform.service.runs import RunService
from agent_platform.worker.jobs import QUEUE_NAME

pytestmark = pytest.mark.integration

IMAGE = "python:3.12-slim"


@pytest.fixture(scope="session")
def env_urls():
    settings = Settings.from_env()
    database_url = os.environ.get("DATABASE_URL") or settings.database_url
    redis_url = os.environ.get("REDIS_URL") or settings.redis_url
    return database_url, redis_url


@pytest.fixture(scope="session", autouse=True)
def sandbox_image_if_needed():
    if Settings.from_env().runner != "sandbox":
        return
    docker_bin = shutil.which("docker")
    if docker_bin is None:
        pytest.skip("docker CLI not on PATH for RUNNER=sandbox")
    inspect = subprocess.run([docker_bin, "image", "inspect", IMAGE], capture_output=True)
    if inspect.returncode != 0:
        pulled = subprocess.run([docker_bin, "pull", IMAGE], capture_output=True, timeout=300)
        if pulled.returncode != 0:
            pytest.skip(f"cannot pull {IMAGE} for RUNNER=sandbox")


@pytest.fixture
def ctx(env_urls, tmp_path, monkeypatch):
    database_url, redis_url = env_urls
    monkeypatch.setenv("STORE_DIR", str(tmp_path / "store"))
    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE run_events, runs RESTART IDENTITY CASCADE"))
    connection = redis_lib.Redis.from_url(redis_url)
    connection.flushdb()
    settings = Settings.from_env()
    repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
    queue = RQQueue(redis_url, queue_name=QUEUE_NAME)
    service = RunService(repo, SystemClock(), settings)
    yield {
        "repo": repo,
        "service": service,
        "queue": queue,
        "settings": settings,
        "redis": connection,
    }
    queue.connection.close()
    connection.close()
    engine.dispose()


def create_run(ctx, **over):
    is_sandbox = ctx["settings"].runner == "sandbox"
    payload = dict(
        agent_name="sandbox" if is_sandbox else "echo",
        agent_version="0.1.0",
        input=(
            {"image": IMAGE, "command": ["python", "-c", "print('hi')"]}
            if is_sandbox
            else {"message": "hi"}
        ),
        idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
        timeout_seconds=30,
        max_attempts=3,
    )
    payload.update(over)
    return ctx["service"].create_run(**payload).run


def test_enqueued_job_is_processed_by_a_real_rq_worker(ctx):
    run = create_run(ctx)
    ctx["queue"].enqueue(run.id)

    worker = SimpleWorker([ctx["queue"].queue], connection=ctx["queue"].connection)
    worker.work(burst=True)

    final = ctx["repo"].get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.attempt == 1
    if ctx["settings"].runner == "sandbox":
        assert final.output["exit_code"] == 0
        assert final.output["workspace_out"] == f"manifests/{run.id}/1.json"
        assert (ctx["repo"].get_run(run.id).output["stdout_ref"]).startswith("outputs/")
    else:
        assert final.output == {"message": "hi", "echo": True, "work_seconds": 0.0}
    events, _ = ctx["repo"].list_events(run.id)
    assert [e.type for e in events][-2:] == ["run.started", "run.succeeded"]


def test_duplicate_enqueue_executes_once(ctx):
    run = create_run(ctx)
    ctx["queue"].enqueue(run.id)
    ctx["queue"].enqueue(run.id)

    worker = SimpleWorker([ctx["queue"].queue], connection=ctx["queue"].connection)
    worker.work(burst=True)

    final = ctx["repo"].get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.attempt == 1  # second job saw a non-queued run and skipped
    events, _ = ctx["repo"].list_events(run.id)
    types = [e.type for e in events]
    assert types.count("run.started") == 1
    assert types.count("run.succeeded") == 1


def test_transient_failure_schedules_a_delayed_retry_job(ctx, monkeypatch):
    if ctx["settings"].runner == "sandbox":
        monkeypatch.setattr(
            DockerSandboxRunner,
            "run",
            lambda self, spec: SandboxResult(error="daemon_unavailable"),
        )
        run = create_run(ctx, max_attempts=3)
    else:
        run = create_run(ctx, input={"message": "hi", "fail_times": 1}, max_attempts=3)
    ctx["queue"].enqueue(run.id)

    worker = SimpleWorker(
        [ctx["queue"].queue], connection=ctx["queue"].connection
    )
    worker.work(burst=True)

    after = ctx["repo"].get_run(run.id)
    assert after.status == RunStatus.QUEUED
    assert after.attempt == 1
    events, _ = ctx["repo"].list_events(run.id)
    assert [e.type for e in events][-1] == "run.retry_scheduled"
    scheduled = ctx["queue"].queue.scheduled_job_registry
    assert len(scheduled) >= 1


def test_rq_job_metadata_carries_traceparent(ctx):
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from agent_platform.observability.tracing import create_tracing

    exporter = InMemorySpanExporter()
    tracing = create_tracing(exporter=exporter)
    try:
        run = create_run(ctx)
        with tracing.span("queue.enqueue", attributes={"run_id": run.id}) as span:
            ctx["queue"].enqueue(run.id)
        sc = span.get_span_context()
        flags = int(sc.trace_flags) & 0xFF
        expected = f"00-{sc.trace_id:032x}-{sc.span_id:016x}-{flags:02x}"
        job_id = ctx["queue"].queue.job_ids[0]
        job = ctx["queue"].queue.fetch_job(job_id)
        assert job is not None
        assert job.meta.get("traceparent") == expected

        with tracing.span("queue.enqueue", attributes={"run_id": run.id}) as span2:
            ctx["queue"].enqueue(run.id, delay_seconds=30)
        sc2 = span2.get_span_context()
        flags2 = int(sc2.trace_flags) & 0xFF
        expected2 = f"00-{sc2.trace_id:032x}-{sc2.span_id:016x}-{flags2:02x}"
        scheduled_id = ctx["queue"].queue.scheduled_job_registry.get_job_ids()[0]
        scheduled = ctx["queue"].queue.fetch_job(scheduled_id)
        assert scheduled is not None
        assert scheduled.meta.get("traceparent") == expected2
    finally:
        tracing.shutdown()


def test_enqueue_resume_posts_job_with_run_and_approval_ids(ctx):
    import uuid

    run = create_run(ctx)
    approval_id = str(uuid.uuid4())
    ctx["queue"].enqueue_resume(run.id, approval_id)
    job_id = ctx["queue"].queue.job_ids[0]
    job = ctx["queue"].queue.fetch_job(job_id)
    assert job is not None
    assert job.func_name.endswith("process_resume_job")
    assert tuple(job.args) == (run.id, approval_id)
    assert run.id in ctx["queue"].pending_run_ids()


def test_ping_reports_redis_health(ctx):
    assert ctx["queue"].ping() is True
    bad = RQQueue("redis://127.0.0.1:1/0")
    assert bad.ping() is False


def test_reconciler_requeues_lost_queued_runs_after_redis_flush(ctx):
    from agent_platform.service.reconciler import Reconciler

    queue = ctx["queue"]
    lost = create_run(ctx)
    scheduled = create_run(ctx)
    queue.enqueue(lost.id)
    queue.enqueue(scheduled.id, delay_seconds=30)
    assert queue.pending_run_ids() == {lost.id, scheduled.id}
    assert len(queue.queue) == 1
    assert len(queue.queue.scheduled_job_registry) == 1

    reconciler = Reconciler(
        ctx["repo"],
        queue,
        SystemClock(),
        replace(ctx["settings"], reconcile_age_seconds=0.0),
    )
    live_report = reconciler.tick()
    assert live_report.requeued == ()
    assert len(queue.queue) == 1

    # Simulate a Redis crash/restart that loses all in-memory queue and scheduled data.
    ctx["redis"].flushdb()
    assert queue.pending_run_ids() == set()
    assert len(queue.queue) == 0
    assert len(queue.queue.scheduled_job_registry) == 0

    lost_report = reconciler.tick()
    assert set(lost_report.requeued) == {lost.id, scheduled.id}
    assert len(queue.queue) == 2
    worker = SimpleWorker([queue.queue], connection=queue.connection)
    worker.work(burst=True)

    for run_id in (lost.id, scheduled.id):
        final = ctx["repo"].get_run(run_id)
        assert final.status == RunStatus.SUCCEEDED
        assert final.attempt == 1
        events, _ = ctx["repo"].list_events(run_id, limit=100)
        assert [e.type for e in events].count("run.started") == 1
        assert [e.type for e in events].count("run.succeeded") == 1
    # A second reconciliation pass does not duplicate enqueues once jobs are gone.
    assert reconciler.tick().requeued == ()


def test_retry_scheduler_fails_over_after_short_lock_ttl_and_enqueues_due_job(ctx):
    from agent_platform.service.retry_scheduler import RetryScheduler

    queue = ctx["queue"]
    lock_key = "rq:scheduler-lock:runs"
    scheduler_a = RetryScheduler(
        queue,
        queue_name=QUEUE_NAME,
        tick_seconds=0.05,
        lock_ttl_seconds=1,
        owner_token="owner-a",
    )
    scheduler_b = RetryScheduler(
        queue,
        queue_name=QUEUE_NAME,
        tick_seconds=0.05,
        lock_ttl_seconds=1,
        owner_token="owner-b",
    )
    assert scheduler_a.tick() is True
    assert ctx["redis"].get(lock_key) == b"owner-a"
    ttl = ctx["redis"].ttl(lock_key)
    assert 0 < ttl <= 1  # lock TTL is shortened for fast failover, not RQ's 61s
    assert scheduler_b.tick() is False
    assert ctx["redis"].get(lock_key) == b"owner-a"

    run = create_run(ctx)
    queue.enqueue(run.id, delay_seconds=0.1)
    scheduled = queue.queue.scheduled_job_registry
    assert len(scheduled) == 1
    assert len(queue.queue) == 0
    assert scheduler_b.tick() is False
    assert len(scheduled) == 1  # non-owner never moves scheduled jobs

    # Simulate the owner dying: stop refreshing and let the short lock TTL expire.
    deadline = time.monotonic() + 4.0
    while time.monotonic() < deadline and ctx["redis"].exists(lock_key):
        time.sleep(0.05)
    assert not ctx["redis"].exists(lock_key)
    time.sleep(0.1)  # ensure the delayed job timestamp is due

    assert scheduler_b.tick() is True
    assert ctx["redis"].get(lock_key) == b"owner-b"
    assert ctx["redis"].ttl(lock_key) <= 1
    assert len(scheduled) == 0
    assert len(queue.queue) == 1
    assert queue.queue.job_ids  # moved exactly one delayed job back to the live queue
    assert scheduler_a.tick() is False

    scheduler_b.release()
    assert ctx["redis"].get(lock_key) is None
