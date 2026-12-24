"""Integration tests against a real PostgreSQL 16 database.

Run in CI or locally with DATABASE_URL pointing at a migrated database:
    alembic upgrade head && pytest -m integration
"""

from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.models import ScheduleRow
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import IdempotencyKeyExists, InvalidTransition, TriggerKeyExists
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
        conn.execute(
            text("TRUNCATE TABLE run_events, runs, schedules RESTART IDENTITY CASCADE")
        )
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
    clock.advance(1)
    cron = create(
        repo,
        clock,
        idempotency_key="key-cron-01",
        trigger_type="cron",
        trigger_key="cron|schedule|slot-1",
    ).run.id
    cron_items, cron_total = repo.list_runs(trigger_type="cron", limit=10, offset=0)
    assert cron_total == 1 and [r.id for r in cron_items] == [cron]
    api_items, api_total = repo.list_runs(agent_name="echo", trigger_type="api", limit=10)
    assert api_total == 4 and all(r.trigger_type == "api" for r in api_items)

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


def test_runtime_gauge_queries_on_postgres(repo):
    clock = FakeClock()
    service = svc_for(repo, clock)
    run = create(repo, clock).run
    assert repo.count_running() == 0
    assert repo.oldest_queued_at() == run.created_at
    assert repo.latest_running_heartbeat_at() is None

    claimed = service.claim(run.id)
    assert claimed is not None
    assert repo.count_running() == 1
    assert repo.oldest_queued_at() is None
    assert repo.latest_running_heartbeat_at() == clock.now()

    clock.advance(5)
    assert service.heartbeat(claimed) is True
    assert repo.latest_running_heartbeat_at() == clock.now()


def test_events_after_seq_cursor_on_postgres(repo):
    clock = FakeClock()
    service = svc_for(repo, clock)
    run = create(repo, clock).run
    claimed = service.claim(run.id)
    assert claimed is not None
    assert service.complete_success(claimed, {"ok": True}) is True

    page, total = repo.list_events(run.id, limit=2, after_seq=1)
    assert [e.seq for e in page] == [2, 3] and total == 3
    page2, total2 = repo.list_events(run.id, limit=2, after_seq=3)
    assert [e.seq for e in page2] == [4] and total2 == 1
    empty, empty_total = repo.list_events(run.id, limit=2, after_seq=4)
    assert empty == [] and empty_total == 0
    all_events, all_total = repo.list_events(run.id, after_seq=0)
    assert [e.seq for e in all_events] == [1, 2, 3, 4] and all_total == 4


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
    refreshed = repo.get_run(running_run.id)
    assert refreshed.heartbeat_at == clock.now()
    assert refreshed.lease_expires_at == clock.now() + timedelta(seconds=30)
    assert service.finish_cancelled(claimed) is True
    final_cancelled = repo.get_run(running_run.id)
    assert final_cancelled.status == RunStatus.CANCELLED
    assert final_cancelled.attempt_token is None
    assert final_cancelled.lease_owner is None and final_cancelled.lease_expires_at is None
    with pytest.raises(InvalidTransition):
        service.cancel_run(running_run.id)


def test_stale_attempt_heartbeat_and_complete_affect_zero_rows_on_postgres(repo):
    clock = FakeClock()
    service = svc_for(repo, clock)
    run = create(repo, clock).run
    claimed = service.claim(run.id)
    assert claimed is not None and claimed.attempt_token is not None
    assert claimed.lease_owner == "worker-local"
    assert claimed.lease_expires_at == clock.now() + timedelta(seconds=30)

    new_token = str(uuid.uuid4())
    takeover = repo.guarded_update(
        run.id,
        expected_row_version=claimed.row_version,
        expected_status=RunStatus.RUNNING,
        changes={"attempt_token": new_token},
        events=[],
        now=clock.now(),
        bump_version=False,
    )
    assert takeover is not None and takeover.attempt_token == new_token

    clock.advance(5)
    assert service.heartbeat(claimed) is False
    assert service.complete_success(claimed, {"stale": True}) is False
    assert service.complete_failure(claimed, "stale", "stale") is False
    assert service.complete_timeout(claimed) is False
    assert service.finish_cancelled(claimed) is False

    after = repo.get_run(run.id)
    assert after.status == RunStatus.RUNNING
    assert after.attempt_token == new_token
    assert after.heartbeat_at == claimed.heartbeat_at
    events, total = repo.list_events(run.id)
    assert total == 3 and [e.type for e in events] == [
        "run.created",
        "run.queued",
        "run.started",
    ]
    assert service.complete_success(takeover, {"ok": True}) is True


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


def create_with_trigger(repo, clock, *, trigger_key, trigger_type="cron", **over):
    now = clock.now()
    payload = dict(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
        timeout_seconds=30,
        max_attempts=3,
        idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
        now=now,
        trigger_type=trigger_type,
        trigger_key=trigger_key,
    )
    payload.update(over)
    run, events = new_run(**payload)
    return repo.create_run(run, events)


def test_trigger_key_unique_partial_index_on_postgres(repo):
    clock = FakeClock()
    # M1-style api runs have no trigger_key and may coexist (partial unique index).
    first_api = create(repo, clock, idempotency_key="key-null-1").run
    second_api = create(repo, clock, idempotency_key="key-null-2").run
    assert first_api.trigger_key is None and second_api.trigger_key is None
    assert first_api.schedule_id is None and second_api.schedule_id is None

    trigger_key = "cron|schedule-1|2026-01-01T00:00:00Z"
    first = create_with_trigger(repo, clock, trigger_key=trigger_key)
    assert first.trigger_type == "cron" and first.trigger_key == trigger_key
    assert repo.find_by_trigger_key(trigger_key).id == first.id
    assert repo.find_by_trigger_key("trigger-key-missing") is None

    with pytest.raises(TriggerKeyExists):
        create_with_trigger(repo, clock, trigger_key=trigger_key)

    assert repo.find_by_trigger_key(trigger_key).id == first.id
    runs, total = repo.list_runs(limit=100)
    assert total == 3
    events, event_total = repo.list_events(first.id)
    assert event_total == 2  # rejected duplicate wrote no events

    other = create_with_trigger(
        repo, clock, trigger_key="cron|schedule-1|2026-01-01T00:05:00Z"
    )
    assert other.id != first.id
    assert repo.find_by_trigger_key(other.trigger_key).id == other.id


def test_schedule_repository_roundtrip_on_postgres(repo):
    from agent_platform.domain.models import Schedule

    now = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    schedule = Schedule(
        id=str(uuid.uuid4()),
        agent_name="echo",
        agent_version="0.1.0",
        cron_expr="0 9 * * 1-5",
        timezone="Asia/Ho_Chi_Minh",
        input={"message": "morning"},
        timeout_seconds=45,
        max_attempts=2,
        enabled=True,
        next_run_at=now,
        last_slot_utc=None,
        created_at=now,
        updated_at=now,
    )
    created = repo.create_schedule(schedule)
    assert created == schedule
    fetched = repo.get_schedule(schedule.id)
    assert fetched == schedule
    assert fetched.timezone == "Asia/Ho_Chi_Minh"
    assert fetched.input == {"message": "morning"}
    assert repo.get_schedule("missing") is None


def test_schedule_repository_list_filter_and_update_on_postgres(repo):
    from dataclasses import replace

    from agent_platform.domain.models import Schedule

    now = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    first = Schedule(
        id=str(uuid.uuid4()),
        agent_name="echo",
        agent_version="0.1.0",
        cron_expr="*/5 * * * *",
        timezone="UTC",
        input={"message": "first"},
        timeout_seconds=30,
        max_attempts=3,
        enabled=True,
        next_run_at=now.replace(minute=5),
        last_slot_utc=None,
        created_at=now,
        updated_at=now,
    )
    second = replace(
        first,
        id=str(uuid.uuid4()),
        cron_expr="0 9 * * *",
        input={"message": "second"},
        enabled=False,
        next_run_at=now.replace(day=2),
    )
    repo.create_schedule(second)
    repo.create_schedule(first)

    all_items = repo.list_schedules()
    assert [s.id for s in all_items] == [first.id, second.id]
    assert [s.id for s in repo.list_schedules(enabled=True)] == [first.id]
    assert [s.id for s in repo.list_schedules(enabled=False)] == [second.id]

    updated_at = now.replace(minute=2)
    updated = repo.update_schedule(
        replace(
            first,
            enabled=False,
            cron_expr="*/10 * * * *",
            next_run_at=now.replace(minute=10),
            updated_at=updated_at,
        )
    )
    assert updated is not None
    assert updated.enabled is False and updated.cron_expr == "*/10 * * * *"
    assert updated.next_run_at == now.replace(minute=10)
    assert updated.updated_at == updated_at
    assert repo.get_schedule(first.id) == updated
    assert repo.update_schedule(replace(first, id=str(uuid.uuid4()))) is None
    assert repo.update_schedule(replace(first, id="not-a-uuid")) is None


def test_schedules_table_roundtrip_and_run_link(engine, repo):
    clock = FakeClock()
    now = clock.now()
    schedule_id = str(uuid.uuid4())
    Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        with Session() as session:
            session.add(
                ScheduleRow(
                    id=schedule_id,
                    agent_name="echo",
                    agent_version="0.1.0",
                    cron_expr="*/5 * * * *",
                    timezone="UTC",
                    input={"message": "hi"},
                    timeout_seconds=30,
                    max_attempts=3,
                    enabled=True,
                    next_run_at=now,
                    last_slot_utc=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()
            row = session.get(ScheduleRow, schedule_id)
            assert row is not None
            assert row.cron_expr == "*/5 * * * *" and row.timezone == "UTC"
            assert row.input == {"message": "hi"}
            assert row.enabled is True and row.enabled is not None
            assert row.last_slot_utc is None and row.next_run_at == now

        trigger_key = f"cron|{schedule_id}|2026-01-01T00:05:00Z"
        run, events = new_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "hi"},
            timeout_seconds=30,
            max_attempts=3,
            idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
            now=now,
            trigger_type="cron",
            trigger_key=trigger_key,
            schedule_id=schedule_id,
        )
        stored = repo.create_run(run, events)
        fetched = repo.get_run(stored.id)
        assert fetched.trigger_type == "cron"
        assert fetched.trigger_key == trigger_key
        assert fetched.schedule_id == schedule_id
    finally:
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE TABLE run_events, runs RESTART IDENTITY CASCADE"))
            conn.execute(text("DELETE FROM schedules"))
