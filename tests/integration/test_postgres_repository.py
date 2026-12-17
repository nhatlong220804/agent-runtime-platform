"""Integration tests against a real PostgreSQL 16 database.

Run in CI or locally with DATABASE_URL pointing at a migrated database:
    alembic upgrade head && pytest -m integration
"""

from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import IdempotencyKeyExists, InvalidTransition
from agent_platform.domain.models import new_run
from agent_platform.domain.status import RunStatus
from agent_platform.service.runs import RunService

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


@pytest.fixture(scope="session")
def engine(database_url):
    eng = create_engine(database_url, pool_pre_ping=True, future=True)
    yield eng
    eng.dispose()


@pytest.fixture
def repo(engine):
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE TABLE run_events, runs RESTART IDENTITY CASCADE"))
    return SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))


def svc_for(repo, clock=None) -> RunService:
    return RunService(repo, clock or FakeClock())


def create(repo, clock=None, **over):
    payload = dict(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
        idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
        timeout_seconds=30,
        max_attempts=3,
    )
    payload.update(over)
    return svc_for(repo, clock).create_run(**payload)


def test_create_roundtrip_with_events(repo):
    result = create(repo)
    assert result.created is True
    run = result.run
    fetched = repo.get_run(run.id)
    assert fetched == run
    assert fetched.status == RunStatus.QUEUED
    events, total = repo.list_events(run.id)
    assert total == 2
    assert [e.seq for e in events] == [1, 2]
    assert [e.type for e in events] == ["run.created", "run.queued"]


def test_unique_idempotency_constraint_is_enforced_by_the_database(repo):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    run, events = new_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
        timeout_seconds=30,
        max_attempts=3,
        idempotency_key="key-dup-0001",
        now=now,
    )
    repo.create_run(run, events)
    run2, events2 = new_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
        timeout_seconds=30,
        max_attempts=3,
        idempotency_key="key-dup-0001",
        now=now,
    )
    with pytest.raises(IdempotencyKeyExists):
        repo.create_run(run2, events2)
    _, total = repo.list_runs()
    assert total == 1


def test_concurrent_create_same_key_resolves_to_one_run(repo):
    key = f"key-race-{uuid.uuid4().hex[:8]}"
    barrier = threading.Barrier(2)

    def go():
        service = svc_for(repo)
        barrier.wait(timeout=5)
        return service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "hi"},
            idempotency_key=key,
            timeout_seconds=30,
            max_attempts=3,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: go(), range(2)))

    ids = {r.run.id for r in results}
    assert len(ids) == 1
    assert sorted(r.created for r in results) == [False, True]
    _, total = repo.list_runs()
    assert total == 1
    events, event_total = repo.list_events(next(iter(ids)))
    assert event_total == 2  # the loser did not append duplicate created/queued events


def test_guarded_update_and_terminal_immutability(repo):
    clock = FakeClock()
    service = svc_for(repo, clock)
    run = create(repo, clock).run
    claimed = service.claim(run.id)
    assert claimed is not None and claimed.attempt == 1

    assert service.complete_success(claimed, {"echo": True}) is True
    assert service.complete_success(claimed, {"echo": True}) is False
    assert service.complete_failure(claimed, "late", "late") is False
    final = repo.get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    events, _ = repo.list_events(run.id)
    assert [e.type for e in events].count("run.succeeded") == 1

    # a stale expected status/version affects zero rows
    assert (
        repo.guarded_update(
            run.id,
            expected_row_version=claimed.row_version,
            expected_status=RunStatus.RUNNING,
            changes={"status": RunStatus.FAILED},
            events=[],
            now=clock.now(),
        )
        is None
    )


def test_concurrent_claims_produce_one_winner(repo):
    clock = FakeClock()
    run = create(repo, clock).run
    barrier = threading.Barrier(2)

    def claim():
        barrier.wait(timeout=5)
        return svc_for(repo, clock).claim(run.id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: claim(), range(2)))

    winners = [r for r in results if r is not None]
    assert len(winners) == 1
    final = repo.get_run(run.id)
    assert final.status == RunStatus.RUNNING
    assert final.attempt == 1
    events, _ = repo.list_events(run.id)
    assert [e.type for e in events].count("run.started") == 1


def test_filters_pagination_and_event_order(repo):
    clock = FakeClock()
    service = svc_for(repo, clock)
    ids = []
    for i in range(4):
        clock.advance(1)
        ids.append(create(repo, clock, idempotency_key=f"key-{i:06d}").run.id)
    clock.advance(1)
    other = create(repo, clock, agent_name="other", idempotency_key="key-other-1").run.id

    items, total = repo.list_runs(limit=2, offset=0)
    assert total == 5 and len(items) == 2
    assert items[0].id == other  # newest first
    page2, _ = repo.list_runs(limit=2, offset=2)
    assert not ({r.id for r in items} & {r.id for r in page2})

    echo, echo_total = repo.list_runs(agent_name="echo", limit=10, offset=0)
    assert echo_total == 4 and all(r.agent_name == "echo" for r in echo)
    queued, q_total = repo.list_runs(status="queued", limit=10, offset=0)
    assert q_total == 5

    # events for a claimed run: seq continues 1..4 in order
    claimed = service.claim(ids[0])
    assert claimed is not None
    service.complete_success(claimed, {"ok": True})
    events, event_total = repo.list_events(ids[0], limit=2, offset=1)
    assert event_total == 4
    assert [e.seq for e in events] == [2, 3]
    all_events, _ = repo.list_events(ids[0], limit=100, offset=0)
    assert [e.type for e in all_events] == [
        "run.created",
        "run.queued",
        "run.started",
        "run.succeeded",
    ]


def test_cancel_and_heartbeat_on_postgres(repo):
    clock = FakeClock()
    service = svc_for(repo, clock)
    queued = create(repo, clock, idempotency_key="key-cancel-1").run
    cancelled = service.cancel_run(queued.id)
    assert cancelled.status == RunStatus.CANCELLED

    running_run = create(repo, clock, idempotency_key="key-cancel-2").run
    claimed = service.claim(running_run.id)
    assert claimed is not None
    flagged = service.cancel_run(running_run.id)
    assert flagged.status == RunStatus.RUNNING and flagged.cancel_requested is True
    assert flagged.row_version == claimed.row_version
    again = service.cancel_run(running_run.id)
    assert again.cancel_requested is True
    events, _ = repo.list_events(running_run.id)
    assert [e.type for e in events].count("run.cancel_requested") == 1

    clock.advance(3)
    assert service.heartbeat(claimed) is True
    assert repo.get_run(running_run.id).heartbeat_at == clock.now()
    assert service.finish_cancelled(claimed) is True
    assert repo.get_run(running_run.id).status == RunStatus.CANCELLED
    with pytest.raises(InvalidTransition):
        service.cancel_run(running_run.id)


def test_recover_stale_runs_on_postgres(repo):
    clock = FakeClock()
    service = svc_for(repo, clock)
    run = create(repo, clock).run
    claimed = service.claim(run.id)
    assert claimed is not None
    assert repo.list_stale_running(clock.now()) == []
    clock.advance(61)
    stale = repo.list_stale_running(clock.now())
    assert [r.id for r in stale] == [run.id]
    requeued = service.recover_stale_runs()
    assert requeued == [run.id]
    after = repo.get_run(run.id)
    assert after.status == RunStatus.QUEUED
    assert after.attempt == 1
    events, _ = repo.list_events(run.id)
    assert [e.type for e in events][-2:] == ["run.recovered", "run.retry_scheduled"]
