from __future__ import annotations

from datetime import timedelta

import pytest

from agent_platform.domain.errors import IdempotencyKeyExists, TriggerKeyExists
from agent_platform.domain.models import new_event, new_run
from agent_platform.domain.status import RunStatus


def _new(key="key-0001", agent="echo", now=None, trigger_type="api", trigger_key=None):
    run, events = new_run(
        agent_name=agent,
        agent_version="0.1.0",
        input={"message": "hi"},
        timeout_seconds=30,
        max_attempts=3,
        idempotency_key=key,
        trigger_type=trigger_type,
        trigger_key=trigger_key,
        now=now or __import__("datetime").datetime(2026, 1, 1, tzinfo=__import__("datetime").UTC),
    )
    return run, events


def test_create_and_get_run(repo):
    run, events = _new()
    created = repo.create_run(run, events)
    assert created.id == run.id
    assert created.status == RunStatus.QUEUED
    fetched = repo.get_run(run.id)
    assert fetched == created
    assert repo.get_run("missing") is None


def test_duplicate_idempotency_scope_raises(repo):
    run, events = _new()
    repo.create_run(run, events)
    other, other_events = _new(key="key-9999", agent="other-agent")
    repo.create_run(other, other_events)  # different agent -> different scope
    with pytest.raises(IdempotencyKeyExists):
        repo.create_run(run, events)


def test_find_by_idempotency(repo):
    run, events = _new()
    repo.create_run(run, events)
    assert repo.find_by_idempotency("echo", "key-0001").id == run.id
    assert repo.find_by_idempotency("echo", "nope") is None
    assert repo.find_by_idempotency("other", "key-0001") is None


def test_create_assigns_sequential_event_seq(repo):
    run, events = _new()
    repo.create_run(run, events)
    stored, total = repo.list_events(run.id, limit=10, offset=0)
    assert total == 2
    assert [e.seq for e in stored] == [1, 2]
    assert [e.type for e in stored] == ["run.created", "run.queued"]


def test_list_runs_filters_orders_and_paginates(repo):
    ids = []
    for i in range(5):
        run, events = _new(key=f"key-{i:04d}", agent="echo" if i < 3 else "other")
        stored = repo.create_run(run, events)
        ids.append(stored.id)
    # newest first by created_at then id desc
    items, total = repo.list_runs(limit=2, offset=0)
    assert total == 5 and len(items) == 2
    items2, _ = repo.list_runs(limit=2, offset=2)
    assert len(items2) == 2
    assert {r.id for r in items} & {r.id for r in items2} == set()

    echo, echo_total = repo.list_runs(agent_name="echo", limit=10, offset=0)
    assert echo_total == 3 and all(r.agent_name == "echo" for r in echo)

    queued, q_total = repo.list_runs(status="queued", limit=10, offset=0)
    assert q_total == 5 and len(queued) == 5
    none, n_total = repo.list_runs(status="succeeded", limit=10, offset=0)
    assert n_total == 0 and none == []

    cron_run, cron_events = _new(
        key="key-cron01", agent="echo", trigger_type="cron", trigger_key="cron|s|slot-1"
    )
    repo.create_run(cron_run, cron_events)
    cron, cron_total = repo.list_runs(trigger_type="cron", limit=10, offset=0)
    assert cron_total == 1 and [r.id for r in cron] == [cron_run.id]
    api_runs, api_total = repo.list_runs(trigger_type="api", limit=10, offset=0)
    assert api_total == 5 and all(r.trigger_type == "api" for r in api_runs)
    combined, combined_total = repo.list_runs(
        agent_name="echo", trigger_type="cron", limit=10, offset=0
    )
    assert combined_total == 1 and combined[0].id == cron_run.id


def test_guarded_update_rejects_stale_version_and_wrong_status(repo):
    run, events = _new()
    repo.create_run(run, events)
    now = run.created_at + timedelta(seconds=1)

    updated = repo.guarded_update(
        run.id,
        expected_row_version=run.row_version,
        expected_status=RunStatus.QUEUED,
        changes={"status": RunStatus.RUNNING},
        events=[],
        now=now,
    )
    assert updated is not None and updated.row_version == run.row_version + 1

    # stale version: old row_version no longer matches
    stale = repo.guarded_update(
        run.id,
        expected_row_version=run.row_version,
        expected_status=RunStatus.QUEUED,
        changes={"status": RunStatus.CANCELLED},
        events=[],
        now=now,
    )
    assert stale is None
    assert repo.get_run(run.id).status == RunStatus.RUNNING

    # correct version but wrong expected status
    wrong_status = repo.guarded_update(
        run.id,
        expected_row_version=updated.row_version,
        expected_status=RunStatus.QUEUED,
        changes={"status": RunStatus.CANCELLED},
        events=[],
        now=now,
    )
    assert wrong_status is None


def test_guarded_update_bump_version_false_and_extra_conditions(repo):
    run, events = _new()
    repo.create_run(run, events)
    now = run.created_at + timedelta(seconds=1)
    running = repo.guarded_update(
        run.id,
        expected_row_version=run.row_version,
        expected_status=RunStatus.QUEUED,
        changes={"status": RunStatus.RUNNING, "attempt": 1},
        events=[],
        now=now,
    )
    assert running is not None and running.row_version == 2

    flagged = repo.guarded_update(
        run.id,
        expected_row_version=running.row_version,
        expected_status=RunStatus.RUNNING,
        changes={"cancel_requested": True},
        events=[new_event(run_id=run.id, event_type="run.cancel_requested", created_at=now)],
        now=now,
        bump_version=False,
        extra_conditions={"cancel_requested": False},
    )
    assert flagged is not None
    assert flagged.row_version == running.row_version  # flag change did not bump version
    assert flagged.cancel_requested is True

    again = repo.guarded_update(
        run.id,
        expected_row_version=running.row_version,
        expected_status=RunStatus.RUNNING,
        changes={"cancel_requested": True},
        events=[new_event(run_id=run.id, event_type="run.cancel_requested", created_at=now)],
        now=now,
        bump_version=False,
        extra_conditions={"cancel_requested": False},
    )
    assert again is None


def test_guarded_update_appends_events_with_continuing_seq(repo):
    run, events = _new()
    repo.create_run(run, events)
    now = run.created_at + timedelta(seconds=1)
    repo.guarded_update(
        run.id,
        expected_row_version=run.row_version,
        expected_status=RunStatus.QUEUED,
        changes={"status": RunStatus.RUNNING},
        events=[
            new_event(run_id=run.id, event_type="a", created_at=now),
            new_event(run_id=run.id, event_type="b", created_at=now),
        ],
        now=now,
    )
    stored, total = repo.list_events(run_id=run.id, limit=100, offset=0)
    assert total == 4
    assert [e.seq for e in stored] == [1, 2, 3, 4]
    assert [e.type for e in stored[-2:]] == ["a", "b"]


def test_heartbeat_only_updates_running_attempt_token(repo):
    from datetime import UTC, datetime, timedelta

    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    run, events = _new(now=t0)
    repo.create_run(run, events)
    later = t0 + timedelta(seconds=5)
    assert repo.heartbeat(run.id, "tok-1", now=t0, lease_expires_at=later) is False

    token = "11111111-1111-4111-8111-111111111111"
    running = repo.guarded_update(
        run.id,
        expected_row_version=run.row_version,
        expected_status=RunStatus.QUEUED,
        changes={
            "status": RunStatus.RUNNING,
            "attempt": 1,
            "attempt_token": token,
            "lease_owner": "w1",
            "lease_expires_at": t0 + timedelta(seconds=30),
            "heartbeat_at": t0,
            "deadline_at": t0 + timedelta(seconds=30),
            "started_at": t0,
        },
        events=[],
        now=t0,
    )
    assert repo.heartbeat(run.id, "wrong-token", now=later, lease_expires_at=later) is False
    assert repo.heartbeat(run.id, token, now=later, lease_expires_at=later) is True
    refreshed = repo.get_run(run.id)
    assert refreshed.heartbeat_at == later
    assert refreshed.lease_expires_at == later
    assert refreshed.row_version == running.row_version  # heartbeat does not bump version


def test_list_stale_running(repo):
    from datetime import UTC, datetime, timedelta

    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    stale_run, ev = _new(key="stale-01", now=t0)
    fresh_run, ev2 = _new(key="fresh-01", now=t0)
    repo.create_run(stale_run, ev)
    repo.create_run(fresh_run, ev2)

    for r, hb in ((stale_run, t0), (fresh_run, t0 + timedelta(seconds=50))):
        repo.guarded_update(
            r.id,
            expected_row_version=1,
            expected_status=RunStatus.QUEUED,
            changes={"status": RunStatus.RUNNING, "attempt": 1, "heartbeat_at": hb},
            events=[],
            now=t0,
        )

    cutoff = t0 + timedelta(seconds=30)
    stale = repo.list_stale_running(cutoff)
    assert [r.id for r in stale] == [stale_run.id]


def test_ping(repo):
    assert repo.ping() is True
    repo.healthy = False
    assert repo.ping() is False


def test_schedule_create_get_roundtrip(repo):
    import uuid
    from datetime import UTC, datetime

    from agent_platform.domain.models import Schedule

    now = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    schedule = Schedule(
        id=str(uuid.uuid4()),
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
    stored = repo.create_schedule(schedule)
    assert stored == schedule
    assert repo.get_schedule(schedule.id) == schedule
    assert repo.get_schedule("missing") is None


def test_trigger_key_is_unique_among_non_null_values(repo):
    from datetime import UTC, datetime

    t0 = datetime(2026, 1, 1, tzinfo=UTC)

    def make(*, key, trigger_key=None, trigger_type="api"):
        run, events = new_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "hi"},
            timeout_seconds=30,
            max_attempts=3,
            idempotency_key=key,
            now=t0,
            trigger_type=trigger_type,
            trigger_key=trigger_key,
        )
        return run, events

    first, first_events = make(key="key-0001", trigger_key="cron|s|slot-1", trigger_type="cron")
    stored = repo.create_run(first, first_events)
    assert stored.trigger_key == "cron|s|slot-1"
    assert repo.find_by_trigger_key("cron|s|slot-1").id == stored.id
    assert repo.find_by_trigger_key("missing-trigger-key") is None

    # NULL trigger keys are not deduplicated (partial unique index semantics on PostgreSQL).
    for key in ("key-0002", "key-0003"):
        run, events = make(key=key)
        repo.create_run(run, events)

    duplicate, duplicate_events = make(
        key="key-0004", trigger_key="cron|s|slot-1", trigger_type="cron"
    )
    with pytest.raises(TriggerKeyExists):
        repo.create_run(duplicate, duplicate_events)
    _, total = repo.list_runs(limit=100)
    assert total == 3
