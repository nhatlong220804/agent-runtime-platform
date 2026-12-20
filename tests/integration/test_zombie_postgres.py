"""Zombie-worker rejection integration test against real PostgreSQL 16 and two workers.

Worker A claims attempt 1 and stalls (no heartbeats). When its lease expires the reaper requeues
the run and worker B claims attempt 2 and succeeds. Worker A then wakes up and finishes late:
its token-guarded completion affects 0 rows, it emits no terminal event, logs
`stale_worker_rejected`, and the run keeps worker B's successful terminal outcome.
"""

from __future__ import annotations

import os
import threading
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.status import RunStatus
from agent_platform.service.reaper import Reaper
from agent_platform.service.runs import RunService
from agent_platform.worker.worker import Worker

pytestmark = pytest.mark.integration


class RecordingQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, float]] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append((run_id, delay_seconds))

    def ping(self) -> bool:
        return True


class BlockingZombieRunner:
    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        self.started = started
        self.release = release

    def run(self, ctx):
        self.started.set()
        if not self.release.wait(timeout=10.0):
            raise RuntimeError("test did not release the zombie worker")
        return {"zombie": True}


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


@pytest.fixture
def engine(database_url):
    eng = create_engine(database_url, pool_pre_ping=True, future=True)
    with eng.begin() as conn:
        conn.execute(
            text("TRUNCATE TABLE run_events, runs, schedules RESTART IDENTITY CASCADE")
        )
    yield eng
    eng.dispose()


@pytest.fixture
def repo(engine):
    return SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))


def test_zombie_worker_cannot_terminate_after_reaper_and_second_worker_succeed(
    repo, caplog
):
    clock = FakeClock()
    settings = Settings()
    queue = RecordingQueue()
    service = RunService(repo, clock, settings)
    created = service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
        idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run

    started = threading.Event()
    release = threading.Event()
    zombie_worker = Worker(
        repo,
        clock,
        settings,
        runner=BlockingZombieRunner(started, release),
        worker_id="worker-zombie",
    )
    result: dict[str, object] = {}

    def run_zombie() -> None:
        result["outcome"] = zombie_worker.process_run(created.id)

    thread = threading.Thread(target=run_zombie, daemon=True)
    thread.start()
    assert started.wait(timeout=5.0)
    running = repo.get_run(created.id)
    assert running is not None and running.status == RunStatus.RUNNING
    assert running.attempt == 1 and running.lease_owner == "worker-zombie"
    first_token = running.attempt_token
    assert first_token is not None

    # The stalled worker makes no heartbeats, so its lease expires and the reaper recovers it.
    clock.advance(41)
    report = Reaper(repo, clock, settings, queue=queue).tick()
    assert report.requeued == (created.id,)
    assert queue.enqueued == [(created.id, 1.0)]

    # A second worker claims the retry and succeeds before the zombie wakes up.
    clock.advance(1.0)
    healthy_worker = Worker(repo, clock, settings, worker_id="worker-healthy")
    healthy = healthy_worker.process_run(created.id)
    assert healthy.outcome == "succeeded"
    after_healthy = repo.get_run(created.id)
    assert after_healthy.status == RunStatus.SUCCEEDED
    assert after_healthy.attempt == 2
    assert after_healthy.attempt_token is None

    with caplog.at_level("WARNING", logger="agent_platform.worker"):
        release.set()
        thread.join(timeout=5.0)
    assert not thread.is_alive()
    assert result["outcome"].outcome == "stale"  # type: ignore[attr-defined]

    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "stale_worker_rejected" in msg
        and created.id in msg
        and "attempt=1" in msg
        and "worker-zombie" in msg
        for msg in messages
    ), messages

    final = repo.get_run(created.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.attempt == 2
    assert final.output == {"message": "hi", "echo": True, "work_seconds": 0.0}
    events, total = repo.list_events(created.id, limit=100)
    types = [e.type for e in events]
    assert total == 7
    assert types == [
        "run.created",
        "run.queued",
        "run.started",
        "run.recovered",
        "run.retry_scheduled",
        "run.started",
        "run.succeeded",
    ]
    assert types.count("run.succeeded") == 1
    assert types.count("run.failed") == 0
    assert types.count("run.timed_out") == 0
    assert events[-1].attempt == 2
