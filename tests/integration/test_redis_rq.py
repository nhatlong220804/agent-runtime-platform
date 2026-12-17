"""Integration tests against a real Redis 7 + RQ worker and real PostgreSQL.

The worker job entry point (`process_run_job`) reads DATABASE_URL / REDIS_URL from the
environment, exactly like the compose worker.
"""

from __future__ import annotations

import os
import uuid

import pytest
import redis as redis_lib
from rq import SimpleWorker
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import SystemClock
from agent_platform.domain.status import RunStatus
from agent_platform.service.queue import RQQueue
from agent_platform.service.runs import RunService
from agent_platform.worker.jobs import QUEUE_NAME

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session")
def env_urls():
    settings = Settings.from_env()
    database_url = os.environ.get("DATABASE_URL") or settings.database_url
    redis_url = os.environ.get("REDIS_URL") or settings.redis_url
    return database_url, redis_url


@pytest.fixture
def ctx(env_urls):
    database_url, redis_url = env_urls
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
    payload = dict(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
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


def test_transient_failure_schedules_a_delayed_retry_job(ctx):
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


def test_ping_reports_redis_health(ctx):
    assert ctx["queue"].ping() is True
    bad = RQQueue("redis://127.0.0.1:1/0")
    assert bad.ping() is False
