from __future__ import annotations

from datetime import timedelta

import pytest

from agent_platform.domain.errors import (
    IdempotencyConflict,
    InvalidRequest,
    InvalidTransition,
    RunNotFound,
)
from agent_platform.domain.status import RunStatus
from agent_platform.service.runs import RunService

BASE = dict(
    agent_name="echo",
    agent_version="0.1.0",
    input={"message": "hello"},
    idempotency_key="key-0001",
)


def make_service(env) -> RunService:
    return RunService(env.repo, env.clock, env.settings)


def test_create_run_starts_queued_with_two_events(env):
    svc = make_service(env)
    result = svc.create_run(**BASE)
    run = result.run
    assert result.created is True
    assert run.status == RunStatus.QUEUED
    assert run.attempt == 0
    assert run.row_version == 1
    assert run.trigger_type == "api"
    assert run.timeout_seconds == 30
    assert run.max_attempts == 3
    events, total = env.repo.list_events(run.id)
    assert total == 2
    assert [e.type for e in events] == ["run.created", "run.queued"]
    assert [e.seq for e in events] == [1, 2]


def test_idempotent_replay_returns_same_run_without_new_events(env):
    svc = make_service(env)
    first = svc.create_run(**BASE)
    second = svc.create_run(**BASE)
    assert second.created is False
    assert second.run.id == first.run.id
    _, total = env.repo.list_events(first.run.id)
    assert total == 2


def test_idempotency_conflict_on_different_body(env):
    svc = make_service(env)
    svc.create_run(**BASE)
    with pytest.raises(IdempotencyConflict) as exc:
        svc.create_run(**{**BASE, "input": {"message": "different"}})
    assert exc.value.code == "idempotency_conflict"


def test_same_key_for_another_agent_is_a_new_run(env):
    svc = make_service(env)
    first = svc.create_run(**BASE)
    second = svc.create_run(**{**BASE, "agent_name": "echo-2"})
    assert second.created is True
    assert second.run.id != first.run.id


def test_trigger_key_create_replays_same_trigger_and_conflicts_on_mismatch(env):
    svc = make_service(env)
    first = svc.create_run(**BASE, trigger_type="webhook", trigger_key="delivery-0001")
    assert first.created is True
    assert first.run.trigger_type == "webhook"
    assert first.run.trigger_key == "delivery-0001"

    replay = svc.create_run(
        **{**BASE, "idempotency_key": "key-other-0001"},
        trigger_type="webhook",
        trigger_key="delivery-0001",
    )
    assert replay.created is False and replay.run.id == first.run.id

    with pytest.raises(IdempotencyConflict):
        svc.create_run(
            **{**BASE, "input": {"message": "different"}},
            trigger_type="webhook",
            trigger_key="delivery-0001",
        )
    with pytest.raises(IdempotencyConflict):
        svc.create_run(**BASE, trigger_type="api", trigger_key="delivery-0001")


def test_create_run_validates_trigger_identity(env):
    svc = make_service(env)
    with pytest.raises(InvalidRequest):
        svc.create_run(**BASE, trigger_type="manual")
    with pytest.raises(InvalidRequest):
        svc.create_run(**BASE, trigger_type="webhook", trigger_key="")
    with pytest.raises(InvalidRequest):
        svc.create_run(**BASE, trigger_type="cron", trigger_key="k" * 129)


def test_create_run_accepts_and_validates_trace_id(env):
    svc = make_service(env)
    trace = "a" * 32
    created = svc.create_run(**BASE, trace_id=trace)
    assert created.run.trace_id == trace
    for bad in ("", "x" * 33, 123):
        with pytest.raises(InvalidRequest):
            svc.create_run(**{**BASE, "idempotency_key": f"key-bad-{uuid_uuid()}"}, trace_id=bad)


def uuid_uuid():
    import uuid

    return uuid.uuid4().hex[:8]


def test_get_unknown_run_raises(env):
    svc = make_service(env)
    with pytest.raises(RunNotFound):
        svc.get_run("00000000-0000-0000-0000-000000000000")


def test_list_runs_validation(env):
    svc = make_service(env)
    svc.create_run(**BASE)
    items, total, limit, offset = svc.list_runs()
    assert total == 1 and limit == 20 and offset == 0
    for kwargs in (
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"status": "bogus"},
        {"trigger_type": "manual"},
    ):
        with pytest.raises(InvalidRequest):
            svc.list_runs(**kwargs)


def test_list_runs_trigger_type_filter(env):
    svc = make_service(env)
    api = svc.create_run(**BASE).run
    cron = svc.create_run(
        **{**BASE, "idempotency_key": "key-0002"},
        trigger_type="cron",
        trigger_key="cron|s|slot-1",
    ).run
    webhook = svc.create_run(
        **{**BASE, "idempotency_key": "key-0003"},
        trigger_type="webhook",
        trigger_key="delivery-0001",
    ).run
    items, total, _, _ = svc.list_runs(trigger_type="cron")
    assert total == 1 and [r.id for r in items] == [cron.id]
    items, total, _, _ = svc.list_runs(trigger_type="webhook")
    assert total == 1 and items[0].id == webhook.id
    items, total, _, _ = svc.list_runs(trigger_type="api")
    assert total == 1 and items[0].id == api.id
    _, total, _, _ = svc.list_runs(status="queued", trigger_type="api")
    assert total == 1


def test_list_events_pagination_and_unknown_run(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    page, total, limit, offset = svc.list_events(run.id, limit=1, offset=1)
    assert total == 2 and limit == 1 and offset == 1
    assert [e.seq for e in page] == [2]
    with pytest.raises(RunNotFound):
        svc.list_events("00000000-0000-0000-0000-000000000000")


def test_list_events_after_seq_cursor_and_validation(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    claimed = svc.claim(run.id)
    assert claimed is not None
    assert svc.complete_success(claimed, {"ok": True}) is True

    page, total, limit, offset = svc.list_events(run.id, limit=2, after_seq=1)
    assert [e.seq for e in page] == [2, 3]
    assert total == 3 and limit == 2 and offset == 0

    page2, total2, _, _ = svc.list_events(run.id, limit=2, after_seq=3)
    assert [e.seq for e in page2] == [4] and total2 == 1

    empty, empty_total, _, _ = svc.list_events(run.id, after_seq=4)
    assert empty == [] and empty_total == 0

    all_events, all_total, _, _ = svc.list_events(run.id, after_seq=0)
    assert [e.seq for e in all_events] == [1, 2, 3, 4] and all_total == 4

    with pytest.raises(InvalidRequest):
        svc.list_events(run.id, after_seq=-1)
    with pytest.raises(InvalidRequest):
        svc.list_events(run.id, after_seq=1, offset=1)


def test_cancel_queued_moves_to_cancelled(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    cancelled = svc.cancel_run(run.id)
    assert cancelled.status == RunStatus.CANCELLED
    assert cancelled.finished_at is not None
    assert cancelled.row_version == run.row_version + 1
    events, _ = env.repo.list_events(run.id)
    assert events[-1].type == "run.cancelled"
    assert events[-1].from_status == RunStatus.QUEUED
    assert svc.claim(run.id) is None  # cancelled work is never claimed


def test_cancel_terminal_raises_invalid_transition(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    claimed = svc.claim(run.id)
    assert svc.complete_success(claimed, {"ok": True})
    with pytest.raises(InvalidTransition) as exc:
        svc.cancel_run(run.id)
    assert exc.value.http_status == 409


def test_cancel_unknown_run_raises(env):
    svc = make_service(env)
    with pytest.raises(RunNotFound):
        svc.cancel_run("00000000-0000-0000-0000-000000000000")


def test_cancel_running_sets_flag_idempotently_then_worker_finishes(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    running = svc.claim(run.id)
    flagged = svc.cancel_run(run.id)
    assert flagged.status == RunStatus.RUNNING
    assert flagged.cancel_requested is True
    assert flagged.row_version == running.row_version  # flag change keeps version

    again = svc.cancel_run(run.id)
    assert again.cancel_requested is True
    events, total = env.repo.list_events(run.id)
    assert total == 4  # created, queued, started, cancel_requested
    assert [e.type for e in events].count("run.cancel_requested") == 1

    assert svc.finish_cancelled(running) is True
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.CANCELLED
    assert final.finished_at is not None


def test_claim_moves_queued_to_running_with_deadline_and_lease_token(env):
    import uuid

    svc = make_service(env)
    run = svc.create_run(**BASE).run
    now = env.clock.now()
    claimed = svc.claim(run.id)
    assert claimed is not None
    assert claimed.status == RunStatus.RUNNING
    assert claimed.attempt == 1
    assert claimed.started_at == now
    assert claimed.heartbeat_at == now
    assert claimed.deadline_at == now + timedelta(seconds=run.timeout_seconds)
    uuid.UUID(claimed.attempt_token)
    assert claimed.lease_owner == env.settings.worker_id
    assert claimed.lease_expires_at == now + timedelta(
        seconds=env.settings.lease_ttl_seconds
    )
    assert claimed.row_version == run.row_version + 1
    events, _ = env.repo.list_events(run.id)
    assert events[-1].type == "run.started"
    assert events[-1].attempt == 1

    other = svc.claim(run.id)  # already running
    assert other is None


def test_second_claim_returns_none(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    assert svc.claim(run.id) is not None
    assert svc.claim(run.id) is None
    refreshed = env.repo.get_run(run.id)
    assert refreshed.attempt == 1


def test_terminal_state_is_immutable(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    claimed = svc.claim(run.id)
    assert svc.complete_success(claimed, {"echo": True}) is True
    # same (stale) claimed object cannot write a second terminal outcome
    assert svc.complete_failure(claimed, "late", "late") is False
    assert svc.complete_timeout(claimed) is False
    assert svc.complete_success(claimed, {"again": True}) is False
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.output == {"echo": True}
    assert final.attempt_token is None
    assert final.lease_owner is None and final.lease_expires_at is None
    events, total = env.repo.list_events(run.id)
    assert total == 4
    assert [e.type for e in events][-1] == "run.succeeded"


def test_stale_attempt_heartbeat_and_complete_affect_zero_rows(env):
    import uuid

    svc = make_service(env)
    run = svc.create_run(**BASE).run
    claimed = svc.claim(run.id)
    assert claimed is not None
    new_token = str(uuid.uuid4())
    # Simulate a takeover that keeps the same row_version: only the token distinguishes writers.
    takeover = env.repo.guarded_update(
        run.id,
        expected_row_version=claimed.row_version,
        expected_status=RunStatus.RUNNING,
        changes={"attempt_token": new_token},
        events=[],
        now=env.clock.now(),
        bump_version=False,
    )
    assert takeover is not None and takeover.attempt_token == new_token
    assert takeover.row_version == claimed.row_version

    env.clock.advance(3)
    assert svc.heartbeat(claimed) is False
    assert svc.complete_success(claimed, {"stale": True}) is False
    assert svc.complete_failure(claimed, "stale", "stale") is False
    assert svc.complete_timeout(claimed) is False
    assert svc.schedule_retry(
        claimed, available_at=env.clock.now() + timedelta(seconds=5)
    ) is False
    assert svc.finish_cancelled(claimed) is False

    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.RUNNING
    assert final.attempt_token == new_token
    assert final.heartbeat_at == claimed.heartbeat_at
    events, total = env.repo.list_events(run.id)
    assert total == 3  # created, queued, started — stale writes emitted nothing
    assert [e.type for e in events] == ["run.created", "run.queued", "run.started"]

    # The writer holding the current token can still finish the attempt.
    assert svc.complete_success(takeover, {"ok": True}) is True
    assert env.repo.get_run(run.id).status == RunStatus.SUCCEEDED


def test_stale_attempt_after_reclaim_cannot_heartbeat_or_complete(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    first = svc.claim(run.id)
    assert first is not None
    env.clock.advance(61)  # stale heartbeat cutoff (M1 primitive; reaper in M3-T08)
    assert svc.recover_stale_runs() == [run.id]
    requeued = env.repo.get_run(run.id)
    assert requeued.status == RunStatus.QUEUED
    assert requeued.attempt_token is None
    assert requeued.lease_owner is None and requeued.lease_expires_at is None

    second = svc.claim(run.id)
    assert second is not None and second.attempt == 2
    assert second.attempt_token != first.attempt_token
    assert second.lease_owner == env.settings.worker_id

    assert svc.heartbeat(first) is False
    assert svc.complete_success(first, {"late": True}) is False
    assert svc.complete_failure(first, "late", "late") is False
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.RUNNING
    assert final.attempt == 2 and final.attempt_token == second.attempt_token
    events, _ = env.repo.list_events(run.id)
    assert [e.type for e in events].count("run.succeeded") == 0
    assert svc.complete_success(second, {"ok": True}) is True


def test_failure_and_timeout_paths(env):
    svc = make_service(env)
    run1 = svc.create_run(**{**BASE, "idempotency_key": "key-0001"}).run
    r1 = svc.claim(run1.id)
    assert svc.complete_failure(r1, "runner_permanent", "boom") is True
    f1 = env.repo.get_run(run1.id)
    assert f1.status == RunStatus.FAILED and f1.error_code == "runner_permanent"

    run2 = svc.create_run(**{**BASE, "idempotency_key": "key-0002"}).run
    r2 = svc.claim(run2.id)
    assert svc.complete_timeout(r2) is True
    f2 = env.repo.get_run(run2.id)
    assert f2.status == RunStatus.TIMED_OUT and f2.error_code == "runner_timeout"
    events, _ = env.repo.list_events(run2.id)
    assert events[-1].type == "run.timed_out"


def test_schedule_retry_then_claim_after_backoff(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    claimed = svc.claim(run.id)  # attempt 1
    assert claimed is not None
    now = env.clock.now()
    assert svc.schedule_retry(claimed, available_at=now + timedelta(seconds=2)) is True

    after = env.repo.get_run(run.id)
    assert after.status == RunStatus.QUEUED
    assert after.attempt == 1
    assert after.heartbeat_at is None and after.deadline_at is None
    assert after.attempt_token is None and after.lease_owner is None
    assert after.lease_expires_at is None
    events, _ = env.repo.list_events(run.id)
    assert events[-1].type == "run.retry_scheduled"
    assert events[-1].to_status == RunStatus.QUEUED

    env.clock.advance(1)
    assert svc.claim(run.id) is None  # not yet available
    env.clock.advance(1)
    second = svc.claim(run.id)
    assert second is not None
    assert second.attempt == 2
    assert second.status == RunStatus.RUNNING


def test_heartbeat_service_updates_timestamp_and_extends_lease(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    claimed = svc.claim(run.id)
    assert claimed is not None
    started_lease = claimed.lease_expires_at
    assert started_lease == env.clock.now() + timedelta(
        seconds=env.settings.lease_ttl_seconds
    )
    env.clock.advance(5)
    assert svc.heartbeat(claimed) is True
    refreshed = env.repo.get_run(run.id)
    assert refreshed.heartbeat_at == env.clock.now()
    assert refreshed.lease_expires_at == env.clock.now() + timedelta(
        seconds=env.settings.lease_ttl_seconds
    )
    assert refreshed.lease_expires_at == started_lease + timedelta(seconds=5)
    assert refreshed.row_version == claimed.row_version

    # A heartbeat with a stale token affects zero rows.
    env.clock.advance(5)
    env.repo.guarded_update(
        run.id,
        expected_row_version=refreshed.row_version,
        expected_status=RunStatus.RUNNING,
        changes={"attempt_token": "99999999-9999-4999-8999-999999999999"},
        events=[],
        now=env.clock.now(),
        bump_version=False,
    )
    assert svc.heartbeat(claimed) is False
    unchanged = env.repo.get_run(run.id)
    assert unchanged.heartbeat_at == refreshed.heartbeat_at
    assert unchanged.lease_expires_at == refreshed.lease_expires_at


def test_recover_stale_requeues_when_attempts_remain(env):
    svc = make_service(env)
    run = svc.create_run(**BASE).run
    svc.claim(run.id)
    env.clock.advance(61)
    requeued = svc.recover_stale_runs()
    assert requeued == [run.id]
    after = env.repo.get_run(run.id)
    assert after.status == RunStatus.QUEUED
    assert after.heartbeat_at is None
    events, _ = env.repo.list_events(run.id)
    assert [e.type for e in events][-2:] == ["run.recovered", "run.retry_scheduled"]
    assert svc.claim(run.id).attempt == 2


def test_recover_stale_fails_when_attempts_exhausted(env):
    svc = make_service(env)
    run = svc.create_run(**{**BASE, "max_attempts": 1}).run
    svc.claim(run.id)  # attempt 1 of 1
    env.clock.advance(61)
    assert svc.recover_stale_runs() == []
    after = env.repo.get_run(run.id)
    assert after.status == RunStatus.FAILED
    assert after.error_code == "stale_run_failed"


def test_recover_stale_honours_cancel_request_and_fresh_heartbeat(env):
    svc = make_service(env)
    cancelled_run = svc.create_run(**{**BASE, "idempotency_key": "key-0001"}).run
    svc.claim(cancelled_run.id)
    svc.cancel_run(cancelled_run.id)

    fresh_run = svc.create_run(**{**BASE, "idempotency_key": "key-0002"}).run
    fresh_claim = svc.claim(fresh_run.id)

    env.clock.advance(40)  # < stale_after 60
    assert svc.recover_stale_runs() == []  # both fresh

    svc.heartbeat(fresh_claim)
    env.clock.advance(30)  # total 70 for cancelled_run; fresh heartbeat is 30s old
    requeued = svc.recover_stale_runs()
    assert requeued == []
    assert env.repo.get_run(cancelled_run.id).status == RunStatus.CANCELLED
    assert env.repo.get_run(fresh_run.id).status == RunStatus.RUNNING
