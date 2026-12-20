"""Lease-expiry reaper integration tests against a real PostgreSQL 16 database."""

from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.status import RunStatus
from agent_platform.service.reaper import Reaper
from agent_platform.service.runs import RunService

pytestmark = pytest.mark.integration


class RecordingQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, float]] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append((run_id, delay_seconds))

    def ping(self) -> bool:
        return True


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


@pytest.fixture
def ctx(repo):
    clock = FakeClock()
    settings = Settings()
    queue = RecordingQueue()
    return {
        "repo": repo,
        "clock": clock,
        "settings": settings,
        "queue": queue,
        "service": RunService(repo, clock, settings),
        "reaper": Reaper(repo, clock, settings, queue=queue),
    }


def create(ctx, *, max_attempts=3, key=None, agent_name="echo"):
    return ctx["service"].create_run(
        agent_name=agent_name,
        agent_version="0.1.0",
        input={"message": "hi"},
        idempotency_key=key or f"key-{uuid.uuid4().hex[:12]}",
        timeout_seconds=30,
        max_attempts=max_attempts,
    ).run


def test_reaper_requeues_expired_lease_and_reclaim_fences_old_attempt_on_postgres(ctx):
    clock = ctx["clock"]
    run = create(ctx)
    first = ctx["service"].claim(run.id)
    assert first is not None and first.attempt_token is not None
    clock.advance(41)

    report = ctx["reaper"].tick()
    assert report.requeued == (run.id,)
    after = ctx["repo"].get_run(run.id)
    assert after.status == RunStatus.QUEUED
    assert after.available_at == clock.now() + timedelta(seconds=1.0)
    assert after.attempt == 1
    assert after.attempt_token is None and after.lease_owner is None
    assert after.lease_expires_at is None
    assert ctx["queue"].enqueued == [(run.id, 1.0)]
    events, total = ctx["repo"].list_events(run.id, limit=100)
    assert total == 5
    assert [e.type for e in events][-2:] == ["run.recovered", "run.retry_scheduled"]
    assert events[-2].code == "lease_expired" and events[-1].code == "lease_expired"

    # A second reaper pass and the old attempt token cannot recover or finish the run.
    assert ctx["reaper"].tick().recovered == ()
    clock.advance(1.0)
    second = ctx["service"].claim(run.id)
    assert second is not None and second.attempt == 2
    assert second.attempt_token != first.attempt_token
    assert ctx["service"].heartbeat(first) is False
    assert ctx["service"].complete_success(first, {"late": True}) is False
    assert ctx["service"].complete_success(second, {"ok": True}) is True
    final = ctx["repo"].get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED and final.attempt == 2
    assert len(ctx["queue"].enqueued) == 1


def test_reaper_fails_exhausted_lease_on_postgres(ctx):
    clock = ctx["clock"]
    run = create(ctx, max_attempts=1)
    assert ctx["service"].claim(run.id) is not None
    clock.advance(41)

    report = ctx["reaper"].tick()
    assert report.failed == (run.id,)
    after = ctx["repo"].get_run(run.id)
    assert after.status == RunStatus.FAILED
    assert after.error_code == "lease_expired"
    assert after.finished_at == clock.now()
    assert after.attempt_token is None and after.lease_expires_at is None
    events, total = ctx["repo"].list_events(run.id, limit=100)
    assert total == 5
    assert [e.type for e in events][-2:] == ["run.recovered", "run.failed"]
    assert events[-2].code == "lease_expired" and events[-1].code == "lease_expired"
    assert events[-2].to_status == RunStatus.FAILED
    assert events[-1].to_status == RunStatus.FAILED
    assert ctx["queue"].enqueued == []
    assert ctx["reaper"].tick().recovered == ()


def test_reaper_cancels_cancel_requested_expired_lease_on_postgres(ctx):
    clock = ctx["clock"]
    run = create(ctx)
    assert ctx["service"].claim(run.id) is not None
    ctx["service"].cancel_run(run.id)
    clock.advance(41)

    report = ctx["reaper"].tick()
    assert report.cancelled == (run.id,)
    after = ctx["repo"].get_run(run.id)
    assert after.status == RunStatus.CANCELLED
    assert after.cancel_requested is True
    assert after.finished_at == clock.now()
    assert after.attempt_token is None and after.lease_expires_at is None
    events, total = ctx["repo"].list_events(run.id, limit=100)
    assert total == 6
    assert [e.type for e in events][-2:] == ["run.recovered", "run.cancelled"]
    assert events[-2].to_status == RunStatus.CANCELLED
    assert events[-1].to_status == RunStatus.CANCELLED
    assert events[-1].code == "lease_expired"
    assert ctx["queue"].enqueued == []


def test_two_reaper_instances_do_not_double_recover_on_postgres(ctx):
    clock = ctx["clock"]
    runs = [create(ctx, key=f"key-reaper-race-{i}") for i in range(4)]
    for run in runs:
        assert ctx["service"].claim(run.id) is not None
    clock.advance(41)

    reapers = [
        Reaper(ctx["repo"], clock, ctx["settings"], queue=ctx["queue"]) for _ in range(2)
    ]

    def tick(reaper, barrier):
        barrier.wait(timeout=5)
        return reaper.tick()

    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(pool.map(lambda r: tick(r, barrier), reapers))

    requeued_ids = [run_id for report in reports for run_id in report.requeued]
    assert sorted(requeued_ids) == sorted(run.id for run in runs)
    assert len(requeued_ids) == len(set(requeued_ids)) == 4
    assert sorted(ctx["queue"].enqueued) == sorted((run.id, 1.0) for run in runs)
    for run in runs:
        after = ctx["repo"].get_run(run.id)
        assert after.status == RunStatus.QUEUED and after.attempt == 1
        events, total = ctx["repo"].list_events(run.id, limit=100)
        assert total == 5
        types = [e.type for e in events]
        assert types.count("run.recovered") == 1
        assert types.count("run.retry_scheduled") == 1


def test_reaper_does_not_override_worker_completion_or_late_heartbeat_on_postgres(
    ctx, monkeypatch
):
    clock = ctx["clock"]
    run_done = create(ctx, key="key-reaper-done")
    claimed_done = ctx["service"].claim(run_done.id)
    assert claimed_done is not None
    clock.advance(41)
    assert ctx["service"].complete_success(claimed_done, {"ok": True}) is True

    run_heartbeat = create(ctx, key="key-reaper-hb")
    claimed_hb = ctx["service"].claim(run_heartbeat.id)
    assert claimed_hb is not None
    clock.advance(41)
    cutoff = clock.now() - timedelta(seconds=ctx["settings"].reaper_grace_seconds)
    stale_hb_candidates = ctx["repo"].list_expired_leases(cutoff)
    assert [r.id for r in stale_hb_candidates] == [run_heartbeat.id]
    assert ctx["service"].heartbeat(claimed_hb) is True
    renewed = ctx["repo"].get_run(run_heartbeat.id).lease_expires_at

    original = ctx["repo"].list_expired_leases

    def stale_list(cutoff, limit=100):
        candidates = original(cutoff, limit=limit)
        return candidates + stale_hb_candidates

    monkeypatch.setattr(ctx["repo"], "list_expired_leases", stale_list)
    report = ctx["reaper"].tick()
    assert report.recovered == ()

    done = ctx["repo"].get_run(run_done.id)
    assert done.status == RunStatus.SUCCEEDED
    events_done, _ = ctx["repo"].list_events(run_done.id, limit=100)
    assert [e.type for e in events_done] == [
        "run.created",
        "run.queued",
        "run.started",
        "run.succeeded",
    ]

    after_hb = ctx["repo"].get_run(run_heartbeat.id)
    assert after_hb.status == RunStatus.RUNNING
    assert after_hb.heartbeat_at == clock.now()
    assert after_hb.lease_expires_at == renewed
    events_hb, _ = ctx["repo"].list_events(run_heartbeat.id, limit=100)
    assert [e.type for e in events_hb] == ["run.created", "run.queued", "run.started"]
    assert ctx["queue"].enqueued == []
