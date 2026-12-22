from __future__ import annotations

import uuid
from datetime import timedelta

import pytest

from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import (
    ApprovalConflict,
    ApprovalExpired,
    ApprovalNotApproved,
    ApprovalNotFound,
    ApprovalReplayed,
    ApprovalStale,
    InvalidApprovalDecision,
    InvalidRequest,
)
from agent_platform.domain.status import RunStatus
from agent_platform.policy.approvals import Approval, ApprovalService
from agent_platform.service.runs import RunService


def _env():
    clock = FakeClock()
    repo = InMemoryRepository()
    approvals = ApprovalService(repo, clock)
    return clock, repo, approvals


def _claimed_run(service: RunService):
    run = service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "approval service test"},
        idempotency_key=f"approval-svc-{uuid.uuid4().hex[:10]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run
    claimed = service.claim(run.id, worker_id="worker-a")
    assert claimed is not None and claimed.attempt_token is not None
    return claimed


def _approval(clock: FakeClock, run, **overrides) -> Approval:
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
        "expires_at": clock.now() + timedelta(seconds=60),
        "status": "pending",
    }
    payload.update(overrides)
    return Approval(**payload)


def _seed_approval(clock, repo, run, **overrides):
    approval = _approval(clock, run, **overrides)
    repo.create_approval(approval)
    return approval


def test_decide_approve_and_deny_lifecycle_idempotent_repeat_and_conflict():
    clock, repo, approvals = _env()
    runs = RunService(repo, clock)
    run = _claimed_run(runs)
    approval = _seed_approval(clock, repo, run)

    decided = approvals.decide(
        approval.id, decision="approve", actor="alice", reason="looks good"
    )
    assert decided.status == "approved"
    assert decided.decision == "approve"
    assert decided.decided_by == "alice"
    assert decided.decision_reason == "looks good"
    assert decided.decided_at == clock.now()
    assert decided.used_at is None and decided.used_by_tool_call_id is None
    assert repo.get_approval(approval.id) == decided

    # Repeating the same decision is idempotent (first decision/actor/reason stay).
    clock.advance(5)
    repeated = approvals.decide(
        approval.id, decision="approve", actor="bob", reason="again"
    )
    assert repeated == decided
    assert repeated.decided_by == "alice"
    assert repeated.decided_at == decided.decided_at

    with pytest.raises(ApprovalConflict) as conflict:
        approvals.decide(approval.id, decision="deny", actor="bob", reason="no")
    assert conflict.value.code == "decision_conflict"
    assert conflict.value.http_status == 409
    assert repo.get_approval(approval.id) == decided

    # A denied decision is recorded once and conflicts with a later approve.
    run2 = _claimed_run(runs)
    denied_src = _seed_approval(clock, repo, run2)
    denied = approvals.decide(
        denied_src.id, decision="deny", actor="carol", reason="not allowed"
    )
    assert denied.status == "denied" and denied.decision == "deny"
    assert denied.decided_by == "carol" and denied.decision_reason == "not allowed"
    assert approvals.decide(
        denied.id, decision="deny", actor="carol", reason="not allowed"
    ) == denied
    with pytest.raises(ApprovalConflict):
        approvals.decide(denied.id, decision="approve", actor="carol", reason="ok")

    with pytest.raises(ApprovalNotFound) as missing:
        approvals.decide(
            str(uuid.uuid4()), decision="approve", actor="alice", reason="ok"
        )
    assert missing.value.code == "approval_not_found"
    assert missing.value.http_status == 404

    for kwargs in (
        {"decision": "maybe", "actor": "alice", "reason": "ok"},
        {"decision": "approve", "actor": " ", "reason": "ok"},
        {"decision": "approve", "actor": "alice", "reason": " "},
    ):
        target = _seed_approval(clock, repo, _claimed_run(runs))
        with pytest.raises((InvalidApprovalDecision, InvalidRequest)):
            approvals.decide(target.id, **kwargs)
        assert repo.get_approval(target.id).status == "pending"


def test_decide_expired_approval_marks_expired_and_sweeps_pending_list():
    clock, repo, approvals = _env()
    runs = RunService(repo, clock)
    run = _claimed_run(runs)
    expiring = _seed_approval(clock, repo, run)
    still_valid = _seed_approval(
        clock,
        repo,
        _claimed_run(runs),
        expires_at=clock.now() + timedelta(seconds=3600),
    )

    clock.advance(61)
    pending = approvals.list_approvals(status="pending")
    assert [approval.id for approval in pending] == [still_valid.id]
    assert repo.get_approval(expiring.id).status == "expired"
    assert repo.get_approval(expiring.id).decision is None

    with pytest.raises(ApprovalExpired) as expired:
        approvals.decide(
            expiring.id, decision="approve", actor="alice", reason="too late"
        )
    assert expired.value.code == "approval_expired"
    assert expired.value.http_status == 409
    assert repo.get_approval(expiring.id).status == "expired"
    assert repo.get_approval(expiring.id).decision is None

    # Repeat on the expired approval stays expired.
    with pytest.raises(ApprovalExpired):
        approvals.decide(expiring.id, decision="deny", actor="alice", reason="late")
    assert [a.id for a in approvals.list_approvals(status="pending")] == [
        still_valid.id
    ]
    assert [a.id for a in approvals.list_approvals(status="expired")] == [
        expiring.id
    ]


def test_decide_and_list_mark_stale_when_run_attempt_changed():
    clock, repo, approvals = _env()
    runs = RunService(repo, clock)
    run = _claimed_run(runs)
    stale_src = _seed_approval(clock, repo, run)
    valid = _seed_approval(clock, repo, _claimed_run(runs))

    new_token = str(uuid.uuid4())
    updated = repo.guarded_update(
        run.id,
        expected_row_version=run.row_version,
        expected_status=RunStatus.RUNNING,
        changes={"attempt_token": new_token, "attempt": 2},
        events=[],
        now=clock.now(),
    )
    assert updated is not None and updated.attempt_token == new_token

    pending = approvals.list_approvals(status="pending")
    assert [approval.id for approval in pending] == [valid.id]
    assert repo.get_approval(stale_src.id).status == "stale"

    with pytest.raises(ApprovalStale) as stale:
        approvals.decide(
            stale_src.id, decision="approve", actor="alice", reason="old attempt"
        )
    assert stale.value.code == "approval_stale"
    assert stale.value.http_status == 409
    assert repo.get_approval(stale_src.id).status == "stale"
    assert repo.get_approval(stale_src.id).decision is None
    with pytest.raises(ApprovalStale):
        approvals.decide(stale_src.id, decision="deny", actor="alice", reason="old")
    assert [a.id for a in approvals.list_approvals(status="stale")] == [
        stale_src.id
    ]


def test_one_time_use_guard_consume_replay_wrong_call_expired_and_stale():
    clock, repo, approvals = _env()
    runs = RunService(repo, clock)
    run = _claimed_run(runs)
    approval = _seed_approval(clock, repo, run)
    approved = approvals.decide(
        approval.id, decision="approve", actor="alice", reason="ok"
    )

    used = approvals.consume(
        approved.id,
        tool_call_id=approved.tool_call_id,
        attempt_token=approved.attempt_token,
    )
    assert used.used_at == clock.now()
    assert used.used_by_tool_call_id == approved.tool_call_id
    assert used.status == "approved" and used.decision == "approve"
    assert repo.get_approval(approved.id).used_at == used.used_at

    with pytest.raises(ApprovalReplayed) as replay:
        approvals.consume(
            approved.id,
            tool_call_id=approved.tool_call_id,
            attempt_token=approved.attempt_token,
        )
    assert replay.value.code == "approval_replayed"
    assert replay.value.http_status == 409
    assert repo.get_approval(approved.id).used_at == used.used_at

    # Wrong tool call id is treated as replay and does not consume.
    other = _seed_approval(clock, repo, _claimed_run(runs))
    approvals.decide(other.id, decision="approve", actor="alice", reason="ok")
    wrong_call = str(uuid.uuid4())
    with pytest.raises(ApprovalReplayed):
        approvals.consume(
            other.id,
            tool_call_id=wrong_call,
            attempt_token=other.attempt_token,
        )
    assert repo.get_approval(other.id).used_at is None

    # Pending or denied approvals cannot authorize a call.
    pending_src = _seed_approval(clock, repo, _claimed_run(runs))
    with pytest.raises(ApprovalNotApproved) as pending_exc:
        approvals.consume(
            pending_src.id,
            tool_call_id=pending_src.tool_call_id,
            attempt_token=pending_src.attempt_token,
        )
    assert pending_exc.value.code == "approval_required"
    assert pending_exc.value.http_status == 409
    denied_src = _seed_approval(clock, repo, _claimed_run(runs))
    approvals.decide(denied_src.id, decision="deny", actor="alice", reason="no")
    with pytest.raises(ApprovalNotApproved) as denied_exc:
        approvals.consume(
            denied_src.id,
            tool_call_id=denied_src.tool_call_id,
            attempt_token=denied_src.attempt_token,
        )
    assert denied_exc.value.code == "approval_required"

    # Expired approved approval: consume marks expired and raises approval_expired.
    expiring = _seed_approval(
        clock, repo, _claimed_run(runs), expires_at=clock.now() + timedelta(seconds=5)
    )
    approvals.decide(expiring.id, decision="approve", actor="alice", reason="ok")
    clock.advance(6)
    with pytest.raises(ApprovalExpired):
        approvals.consume(
            expiring.id,
            tool_call_id=expiring.tool_call_id,
            attempt_token=expiring.attempt_token,
        )
    assert repo.get_approval(expiring.id).status == "expired"
    assert repo.get_approval(expiring.id).used_at is None

    # Attempt changed after approval: consume marks stale and raises approval_stale.
    stale_src = _seed_approval(clock, repo, _claimed_run(runs))
    approvals.decide(stale_src.id, decision="approve", actor="alice", reason="ok")
    with pytest.raises(ApprovalStale):
        approvals.consume(
            stale_src.id,
            tool_call_id=stale_src.tool_call_id,
            attempt_token=str(uuid.uuid4()),
        )
    assert repo.get_approval(stale_src.id).status == "stale"
    assert repo.get_approval(stale_src.id).used_at is None

    with pytest.raises(ApprovalNotFound):
        approvals.consume(
            str(uuid.uuid4()), tool_call_id=str(uuid.uuid4()), attempt_token="x"
        )
