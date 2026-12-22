from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import ApprovalExists
from agent_platform.domain.models import TAXONOMY_EVENTS
from agent_platform.domain.status import RunStatus
from agent_platform.policy.approvals import Approval
from agent_platform.service.reaper import Reaper
from agent_platform.service.runs import RunService


def _env():
    clock = FakeClock()
    repo = InMemoryRepository()
    settings = Settings()
    service = RunService(repo, clock, settings)
    return clock, repo, settings, service


def _claimed_run(service: RunService):
    run = service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "approval test"},
        idempotency_key=f"approval-{uuid.uuid4().hex[:10]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run
    claimed = service.claim(run.id, worker_id="worker-a")
    assert claimed is not None and claimed.attempt_token is not None
    return claimed


def _approval(run, *, expires_at=None, **overrides) -> Approval:
    payload = {
        "id": str(uuid.uuid4()),
        "tool_call_id": str(uuid.uuid4()),
        "run_id": run.id,
        "attempt_token": run.attempt_token,
        "reason": "policy requires approval for search_policy@1.0.0",
        "decision": None,
        "decided_by": None,
        "decision_reason": None,
        "decided_at": None,
        "expires_at": expires_at
        or datetime(2026, 1, 2, tzinfo=UTC),
        "status": "pending",
    }
    payload.update(overrides)
    return Approval(**payload)


def test_approval_repository_round_trip_unique_tool_call_and_update():
    clock, repo, settings, service = _env()
    run = _claimed_run(service)
    approval = _approval(run)

    created = repo.create_approval(approval)
    assert created == approval
    assert repo.get_approval(created.id) == created
    assert repo.get_approval_by_tool_call(created.tool_call_id) == created
    assert repo.get_approval("missing") is None
    assert repo.get_approval_by_tool_call("missing") is None
    assert repo.list_approvals(status="pending", run_id=run.id) == [created]
    assert repo.list_approvals(status="approved") == []
    assert repo.list_approvals(run_id=run.id) == [created]

    duplicate = _approval(
        run,
        id=str(uuid.uuid4()),
        tool_call_id=created.tool_call_id,
    )
    with pytest.raises(ApprovalExists):
        repo.create_approval(duplicate)

    updated = repo.update_approval(created.id, status="stale")
    assert updated is not None
    assert updated.status == "stale"
    assert updated.used_at is None and updated.decision is None
    assert repo.update_approval("missing", status="stale") is None


def test_suspend_for_approval_blocks_run_clears_lease_and_emits_event():
    clock, repo, settings, service = _env()
    claimed = _claimed_run(service)
    expires_at = clock.now() + timedelta(seconds=60)
    approval_id = str(uuid.uuid4())
    tool_call_id = str(uuid.uuid4())

    suspended = service.suspend_for_approval(
        claimed,
        approval_id=approval_id,
        tool_call_id=tool_call_id,
        tool_name="search_policy",
        tool_version="1.0.0",
        step=3,
        expires_at=expires_at,
    )
    assert suspended is not None
    assert suspended.status is RunStatus.BLOCKED
    assert suspended.attempt_token == claimed.attempt_token
    assert suspended.lease_owner is None and suspended.lease_expires_at is None
    assert suspended.finished_at is None
    assert suspended.attempt == claimed.attempt == 1
    assert suspended.row_version == claimed.row_version + 1

    assert "approval.requested" in TAXONOMY_EVENTS
    events, total = repo.list_events(claimed.id, limit=100)
    assert total == len(events) == 4
    assert [event.type for event in events] == [
        "run.created",
        "run.queued",
        "run.started",
        "approval.requested",
    ]
    event = events[-1]
    assert event.from_status is RunStatus.RUNNING
    assert event.to_status is RunStatus.BLOCKED
    assert event.attempt == 1
    assert event.code == "approval_required"
    assert "search_policy@1.0.0" in (event.message or "")
    assert event.details == {
        "approval_id": approval_id,
        "tool_call_id": tool_call_id,
        "tool_name": "search_policy",
        "tool_version": "1.0.0",
        "step": 3,
        "expires_at": expires_at.isoformat(),
    }

    # Replaying the stale run snapshot is a guard miss and emits nothing.
    again = service.suspend_for_approval(
        claimed,
        approval_id=str(uuid.uuid4()),
        tool_call_id=str(uuid.uuid4()),
        tool_name="search_policy",
        tool_version="1.0.0",
        step=4,
        expires_at=expires_at,
    )
    assert again is None
    events_after, total_after = repo.list_events(claimed.id, limit=100)
    assert total_after == 4 and len(events_after) == 4


def test_suspended_run_releases_worker_slot_and_reaper_ignores_blocked():
    clock, repo, settings, service = _env()
    claimed = _claimed_run(service)
    assert (
        service.suspend_for_approval(
            claimed,
            approval_id=str(uuid.uuid4()),
            tool_call_id=str(uuid.uuid4()),
            tool_name="search_policy",
            tool_version="1.0.0",
            step=1,
            expires_at=clock.now() + timedelta(seconds=60),
        )
        is not None
    )

    assert service.heartbeat(claimed) is False
    assert service.complete_success(claimed, {"ok": True}) is False
    assert service.claim(claimed.id, worker_id="worker-b") is None
    assert repo.get_run(claimed.id).status is RunStatus.BLOCKED

    clock.advance(settings.lease_ttl_seconds + settings.reaper_grace_seconds + 5)
    cutoff = clock.now() - timedelta(seconds=settings.reaper_grace_seconds)
    assert repo.list_expired_leases(cutoff) == []
    report = Reaper(repo, clock, settings).tick()
    assert report.requeued == () and report.failed == () and report.cancelled == ()

    events, total = repo.list_events(claimed.id, limit=100)
    assert total == 4
    assert [event.type for event in events] == [
        "run.created",
        "run.queued",
        "run.started",
        "approval.requested",
    ]
