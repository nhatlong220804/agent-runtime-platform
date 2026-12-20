"""Scheduler loop integration tests against a real PostgreSQL 16 database.

Proves the M3-T02 invariants: two scheduler instances ticking together create one run per due
slot, the session-level advisory lock makes a second instance idle while held, the deterministic
cron trigger key absorbs an already-persisted slot without a duplicate, and overdue schedules
advance to the next future slot without a catch-up burst.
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
from agent_platform.domain.models import Schedule, new_run
from agent_platform.scheduler.cron import cron_trigger_key
from agent_platform.scheduler.loop import SCHEDULER_LOCK_ID, Scheduler

pytestmark = pytest.mark.integration


class RecordingQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, float]] = []
        self.healthy = True

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append((run_id, delay_seconds))

    def ping(self) -> bool:
        return self.healthy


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


def make_schedule(
    repo,
    *,
    next_run_at: datetime,
    cron_expr: str = "*/5 * * * *",
    timezone: str = "UTC",
    enabled: bool = True,
    agent_name: str = "echo",
    agent_version: str = "0.1.0",
    timeout_seconds: int = 30,
    max_attempts: int = 3,
    input: dict | None = None,
) -> Schedule:
    schedule = Schedule(
        id=str(uuid.uuid4()),
        agent_name=agent_name,
        agent_version=agent_version,
        cron_expr=cron_expr,
        timezone=timezone,
        input={"message": "cron"} if input is None else input,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
        enabled=enabled,
        next_run_at=next_run_at,
        last_slot_utc=None,
        created_at=next_run_at,
        updated_at=next_run_at,
    )
    return repo.create_schedule(schedule)


def make_scheduler(engine, clock, queue, *, batch_limit: int = 20) -> Scheduler:
    return Scheduler(engine, queue, clock, tick_seconds=1.0, batch_limit=batch_limit)


def test_two_scheduler_instances_tick_together_create_one_run_per_slot(engine, repo):
    clock = FakeClock()
    slot = clock.now()
    schedule = make_schedule(repo, next_run_at=slot)
    queue = RecordingQueue()
    schedulers = [make_scheduler(engine, clock, queue) for _ in range(2)]

    all_reports = []
    for _ in range(3):
        barrier = threading.Barrier(2)

        def tick(scheduler, barrier=barrier):
            barrier.wait(timeout=5)
            return scheduler.tick()

        with ThreadPoolExecutor(max_workers=2) as pool:
            all_reports.extend(pool.map(tick, schedulers))

    created = [run_id for report in all_reports for run_id in report.created]
    assert len(created) == 1
    _, total = repo.list_runs(limit=100)
    assert total == 1

    run = repo.get_run(created[0])
    assert run is not None
    assert run.trigger_type == "cron"
    assert run.trigger_key == cron_trigger_key(schedule.id, slot, schedule.agent_version)
    assert run.idempotency_key == run.trigger_key
    assert run.schedule_id == schedule.id
    assert run.agent_name == schedule.agent_name and run.agent_version == schedule.agent_version
    assert run.input == schedule.input
    assert run.timeout_seconds == schedule.timeout_seconds
    assert run.max_attempts == schedule.max_attempts
    assert run.status.value == "queued" and run.attempt == 0
    assert queue.enqueued == [(run.id, 0.0)]

    events, event_total = repo.list_events(run.id)
    assert event_total == 2
    assert [e.type for e in events] == ["run.created", "run.queued"]
    assert [e.seq for e in events] == [1, 2]

    after = repo.get_schedule(schedule.id)
    assert after.next_run_at == slot.replace(minute=5)
    assert after.last_slot_utc == slot
    assert after.updated_at == slot


def test_scheduler_is_idle_while_advisory_lock_is_held(engine, repo):
    clock = FakeClock()
    slot = clock.now()
    schedule = make_schedule(repo, next_run_at=slot)
    queue = RecordingQueue()
    scheduler = make_scheduler(engine, clock, queue)

    lock_conn = engine.connect()
    try:
        acquired = lock_conn.execute(
            text("SELECT pg_try_advisory_lock(:lock_id)"), {"lock_id": SCHEDULER_LOCK_ID}
        ).scalar_one()
        assert acquired is True
        idle = scheduler.tick()
        assert idle.locked is False and idle.due == 0 and idle.created == ()
        assert repo.list_runs(limit=10)[1] == 0
        assert repo.get_schedule(schedule.id).next_run_at == slot
        assert lock_conn.execute(
            text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": SCHEDULER_LOCK_ID}
        ).scalar_one() is True
    finally:
        lock_conn.commit()
        lock_conn.close()

    ran = scheduler.tick()
    assert ran.locked is True
    assert len(ran.created) == 1
    assert repo.list_runs(limit=10)[1] == 1


def test_due_select_skips_disabled_and_future_schedules(engine, repo):
    clock = FakeClock()
    now = clock.now()
    disabled = make_schedule(repo, next_run_at=now, enabled=False)
    future = make_schedule(repo, next_run_at=now.replace(minute=30), enabled=True)
    due = make_schedule(repo, next_run_at=now, enabled=True)
    queue = RecordingQueue()
    scheduler = make_scheduler(engine, clock, queue)

    report = scheduler.tick()
    assert report.locked is True and report.due == 1 and len(report.created) == 1
    runs, total = repo.list_runs(limit=10)
    assert total == 1 and runs[0].schedule_id == due.id
    assert repo.get_schedule(disabled.id) == disabled
    assert repo.get_schedule(future.id) == future


def test_existing_trigger_key_is_absorbed_without_duplicate_run(engine, repo):
    clock = FakeClock()
    slot = clock.now()
    schedule = make_schedule(repo, next_run_at=slot)
    trigger_key = cron_trigger_key(schedule.id, slot, schedule.agent_version)
    existing, events = new_run(
        agent_name=schedule.agent_name,
        agent_version=schedule.agent_version,
        input=schedule.input,
        timeout_seconds=schedule.timeout_seconds,
        max_attempts=schedule.max_attempts,
        idempotency_key="existing-cron-key",
        now=slot,
        trigger_type="cron",
        trigger_key=trigger_key,
        schedule_id=schedule.id,
    )
    stored = repo.create_run(existing, events)
    queue = RecordingQueue()
    scheduler = make_scheduler(engine, clock, queue)

    report = scheduler.tick()
    assert report.locked is True and report.due == 1
    assert report.created == () and report.duplicates == 1
    runs, total = repo.list_runs(limit=10)
    assert total == 1 and runs[0].id == stored.id
    assert queue.enqueued == []
    after = repo.get_schedule(schedule.id)
    assert after.next_run_at == slot.replace(minute=5)
    assert after.last_slot_utc == slot


def test_overdue_schedule_fires_due_slot_once_and_skips_to_next_future_slot(engine, repo):
    clock = FakeClock()
    start = clock.now()  # 2026-01-01T09:00:00Z
    clock.advance(17 * 60)  # scheduler wakes up at 09:17
    schedule = make_schedule(repo, next_run_at=start)
    queue = RecordingQueue()
    scheduler = make_scheduler(engine, clock, queue)

    report = scheduler.tick()
    assert report.locked is True and report.due == 1 and len(report.created) == 1
    run = repo.get_run(report.created[0])
    assert run.trigger_key == cron_trigger_key(schedule.id, start, schedule.agent_version)
    after = repo.get_schedule(schedule.id)
    assert after.next_run_at == start.replace(minute=20)  # 09:20, first slot after now
    assert after.last_slot_utc == start

    second = scheduler.tick()
    assert second.due == 0 and second.created == ()
    assert repo.list_runs(limit=10)[1] == 1
    assert len(queue.enqueued) == 1


def test_overdue_schedule_warning_names_skipped_slot(engine, repo, caplog):
    clock = FakeClock()
    start = clock.now()  # 2026-01-01T09:00:00Z
    clock.advance(17 * 60)
    schedule = make_schedule(repo, next_run_at=start)
    queue = RecordingQueue()
    scheduler = make_scheduler(engine, clock, queue)

    with caplog.at_level("WARNING", logger="agent_platform.scheduler"):
        report = scheduler.tick()
    assert report.due == 1 and len(report.created) == 1
    warnings = [r.getMessage() for r in caplog.records if r.name == "agent_platform.scheduler"]
    assert any(
        "scheduler_skipped_missed_slots" in msg
        and schedule.id in msg
        and "2026-01-01T09:00:00+00:00" in msg
        and "2026-01-01T09:05:00+00:00" in msg
        and "2026-01-01T09:20:00+00:00" in msg
        for msg in warnings
    ), warnings


def test_dst_fall_back_creates_two_runs_for_repeated_local_slot(engine, repo):
    # 2026-11-01 America/New_York: 01:30 local happens twice (05:30Z EDT then 06:30Z EST).
    clock = FakeClock(datetime(2026, 11, 1, 5, 30, tzinfo=UTC))
    schedule = make_schedule(
        repo,
        next_run_at=clock.now(),
        cron_expr="30 1 * * *",
        timezone="America/New_York",
    )
    queue = RecordingQueue()
    scheduler = make_scheduler(engine, clock, queue)

    first = scheduler.tick()
    assert len(first.created) == 1
    after_first = repo.get_schedule(schedule.id)
    assert after_first.last_slot_utc == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert after_first.next_run_at == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)

    clock.set(datetime(2026, 11, 1, 6, 30, tzinfo=UTC))
    second = scheduler.tick()
    assert len(second.created) == 1
    after_second = repo.get_schedule(schedule.id)
    assert after_second.last_slot_utc == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    assert after_second.next_run_at == datetime(2026, 11, 2, 6, 30, tzinfo=UTC)

    runs, total = repo.list_runs(limit=10)
    assert total == 2
    by_key = {run.trigger_key for run in runs}
    assert by_key == {
        cron_trigger_key(schedule.id, datetime(2026, 11, 1, 5, 30, tzinfo=UTC), "0.1.0"),
        cron_trigger_key(schedule.id, datetime(2026, 11, 1, 6, 30, tzinfo=UTC), "0.1.0"),
    }
    assert len(queue.enqueued) == 2


def test_dst_spring_forward_skipped_slot_creates_no_run_and_warns(engine, repo, caplog):
    # 2026-03-08 America/New_York: 02:00 jumps to 03:00; 02:30 local does not exist.
    # 2026-03-07 02:30 EST = 07:30Z; next valid slot is 2026-03-09 02:30 EDT = 06:30Z.
    clock = FakeClock(datetime(2026, 3, 7, 7, 30, tzinfo=UTC))
    schedule = make_schedule(
        repo,
        next_run_at=clock.now(),
        cron_expr="30 2 * * *",
        timezone="America/New_York",
    )
    queue = RecordingQueue()
    scheduler = make_scheduler(engine, clock, queue)

    with caplog.at_level("WARNING", logger="agent_platform.scheduler"):
        first = scheduler.tick()
    assert len(first.created) == 1
    after_first = repo.get_schedule(schedule.id)
    assert after_first.last_slot_utc == datetime(2026, 3, 7, 7, 30, tzinfo=UTC)
    assert after_first.next_run_at == datetime(2026, 3, 9, 6, 30, tzinfo=UTC)
    warnings = [r.getMessage() for r in caplog.records if r.name == "agent_platform.scheduler"]
    assert any(
        "scheduler_skipped_nonexistent_local_slot" in msg
        and schedule.id in msg
        and "America/New_York" in msg
        and "2026-03-08T02:30:00" in msg
        for msg in warnings
    ), warnings

    # On the skipped DST day there is no due run.
    clock.set(datetime(2026, 3, 8, 7, 30, tzinfo=UTC))  # 03:30 EDT
    skipped_day = scheduler.tick()
    assert skipped_day.due == 0 and skipped_day.created == ()
    assert repo.list_runs(limit=10)[1] == 1

    clock.set(datetime(2026, 3, 9, 6, 30, tzinfo=UTC))  # 02:30 EDT
    next_day = scheduler.tick()
    assert len(next_day.created) == 1
    runs, total = repo.list_runs(limit=10)
    assert total == 2
    assert {run.trigger_key for run in runs} == {
        cron_trigger_key(schedule.id, datetime(2026, 3, 7, 7, 30, tzinfo=UTC), "0.1.0"),
        cron_trigger_key(schedule.id, datetime(2026, 3, 9, 6, 30, tzinfo=UTC), "0.1.0"),
    }


def test_scheduler_processes_due_schedules_in_batches(engine, repo):
    clock = FakeClock()
    now = clock.now()
    for _ in range(3):
        make_schedule(repo, next_run_at=now)
    queue = RecordingQueue()
    scheduler = make_scheduler(engine, clock, queue, batch_limit=2)

    first = scheduler.tick()
    assert first.due == 2 and len(first.created) == 2
    second = scheduler.tick()
    assert second.due == 1 and len(second.created) == 1
    assert repo.list_runs(limit=10)[1] == 3
