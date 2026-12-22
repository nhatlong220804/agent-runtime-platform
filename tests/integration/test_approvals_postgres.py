"""M4-T09 integration tests: approval decide lifecycle, one-time guard and conflict races on PG."""

from __future__ import annotations

import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import (
    ApprovalConflict,
    ApprovalExpired,
    ApprovalReplayed,
    ApprovalStale,
)
from agent_platform.domain.status import RunStatus
from agent_platform.mcp.contracts import ToolCall
from agent_platform.policy.approvals import Approval, ApprovalService
from agent_platform.service.runs import RunService

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


def _truncate(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE approvals, audit_events, tool_calls, runs "
                "RESTART IDENTITY CASCADE"
            )
        )


def _claimed_run(runs: RunService):
    run = runs.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "pg approval decide"},
        idempotency_key=f"pg-decide-{uuid.uuid4().hex[:10]}",
        timeout_seconds=60,
        max_attempts=3,
    ).run
    claimed = runs.claim(run.id, worker_id="worker-pg")
    assert claimed is not None and claimed.attempt_token is not None
    return claimed


def _pending_approval(
    clock: FakeClock, run, *, expires_in: int = 60, tool_call_id: str | None = None
) -> Approval:
    return Approval(
        id=str(uuid.uuid4()),
        tool_call_id=tool_call_id or str(uuid.uuid4()),
        run_id=run.id,
        attempt_token=run.attempt_token,
        reason="policy requires approval for search_policy@1.0.0",
        decision=None,
        decided_by=None,
        decision_reason=None,
        decided_at=None,
        expires_at=clock.now() + timedelta(seconds=expires_in),
        status="pending",
    )


def _seed_approval(
    clock: FakeClock, repo: SqlRepository, run, *, expires_in: int = 60, step: int = 1
) -> Approval:
    tool_call = repo.create_tool_call(
        ToolCall(
            id=str(uuid.uuid4()),
            run_id=run.id,
            attempt_token=run.attempt_token,
            step=step,
            tool_name="search_policy",
            tool_version="1.0.0",
            args_hash="a" * 64,
            args_summary={"keys": ["query"], "size_bytes": 22},
            status="awaiting_approval",
            policy_rule_id=None,
            reason_code="approval_required",
            started_at=None,
            finished_at=None,
            latency_ms=None,
            output_bytes=None,
            result_summary=None,
            error_code=None,
            audit_id=None,
        )
    )
    approval = _pending_approval(
        clock, run, expires_in=expires_in, tool_call_id=tool_call.id
    )
    return repo.create_approval(approval)


def test_approval_decide_lifecycle_consume_and_concurrency_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
        clock = FakeClock()
        runs = RunService(repo, clock, Settings.from_env())
        approvals = ApprovalService(repo, clock)

        # Approve -> idempotent repeat -> conflict -> one-time consume.
        run1 = _claimed_run(runs)
        source1 = _seed_approval(clock, repo, run1)
        approved = approvals.decide(
            source1.id, decision="approve", actor="alice", reason="looks good"
        )
        assert approved.status == "approved" and approved.decision == "approve"
        assert approved.decided_by == "alice" and approved.decision_reason == "looks good"
        assert approved.decided_at == clock.now()
        assert repo.get_approval(source1.id) == approved
        audits = repo.list_audit_events(run_id=run1.id)
        assert len(audits) == 1
        assert audits[0].action == "approval.decide"
        assert audits[0].actor == "alice" and audits[0].decision == "approve"
        assert audits[0].approval_id == source1.id

        clock.advance(5)
        repeated = approvals.decide(
            source1.id, decision="approve", actor="bob", reason="again"
        )
        assert repeated == approved
        assert len(repo.list_audit_events(run_id=run1.id)) == 1
        with pytest.raises(ApprovalConflict) as conflict:
            approvals.decide(source1.id, decision="deny", actor="bob", reason="no")
        assert conflict.value.code == "decision_conflict"

        used = approvals.consume(
            approved.id,
            tool_call_id=approved.tool_call_id,
            attempt_token=approved.attempt_token,
        )
        assert used.used_at == clock.now()
        assert used.used_by_tool_call_id == approved.tool_call_id
        stored = repo.get_approval(approved.id)
        assert stored.used_at == used.used_at
        assert stored.used_by_tool_call_id == approved.tool_call_id
        with pytest.raises(ApprovalReplayed) as replay:
            approvals.consume(
                approved.id,
                tool_call_id=approved.tool_call_id,
                attempt_token=approved.attempt_token,
            )
        assert replay.value.code == "approval_replayed"
        assert repo.get_approval(approved.id).used_at == used.used_at

        # Deny lifecycle.
        run2 = _claimed_run(runs)
        source2 = _seed_approval(clock, repo, run2)
        denied = approvals.decide(
            source2.id, decision="deny", actor="carol", reason="not allowed"
        )
        assert denied.status == "denied" and denied.decision == "deny"
        assert approvals.decide(
            source2.id, decision="deny", actor="carol", reason="not allowed"
        ) == denied
        with pytest.raises(ApprovalConflict):
            approvals.decide(source2.id, decision="approve", actor="carol", reason="ok")

        # Expiry persists status expired and blocks decide/consume.
        run3 = _claimed_run(runs)
        source3 = _seed_approval(clock, repo, run3, expires_in=5)
        approvals.decide(source3.id, decision="approve", actor="alice", reason="ok")
        clock.advance(6)
        with pytest.raises(ApprovalExpired) as expired:
            approvals.decide(source3.id, decision="deny", actor="alice", reason="late")
        assert expired.value.code == "approval_expired"
        expired_row = repo.get_approval(source3.id)
        assert expired_row.status == "expired" and expired_row.used_at is None

        # Attempt token changed: stale persisted and blocked.
        run4 = _claimed_run(runs)
        source4 = _seed_approval(clock, repo, run4)
        new_token = str(uuid.uuid4())
        updated = repo.guarded_update(
            run4.id,
            expected_row_version=run4.row_version,
            expected_status=RunStatus.RUNNING,
            changes={"attempt_token": new_token, "attempt": 2},
            events=[],
            now=clock.now(),
        )
        assert updated is not None
        with pytest.raises(ApprovalStale) as stale:
            approvals.decide(source4.id, decision="approve", actor="alice", reason="old")
        assert stale.value.code == "approval_stale"
        stale_row = repo.get_approval(source4.id)
        assert stale_row.status == "stale" and stale_row.decision is None

        # Concurrent conflicting decisions: one wins, the other gets decision_conflict.
        run5 = _claimed_run(runs)
        source5 = _seed_approval(clock, repo, run5)
        barrier = threading.Barrier(2)

        def decide(decision: str, actor: str, reason: str):
            barrier.wait()
            try:
                return (
                    "ok",
                    approvals.decide(
                        source5.id, decision=decision, actor=actor, reason=reason
                    ),
                )
            except ApprovalConflict as exc:
                return ("conflict", exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(decide, "approve", "alice", "yes"),
                pool.submit(decide, "deny", "bob", "no"),
            ]
            results = [future.result() for future in futures]
        assert sorted(kind for kind, _ in results) == ["conflict", "ok"]
        winner = next(value for kind, value in results if kind == "ok")
        final = repo.get_approval(source5.id)
        assert final.status == winner.status and final.decision == winner.decision
        assert final.decided_by == winner.decided_by
        final_audits = [
            audit
            for audit in repo.list_audit_events(run_id=run5.id)
            if audit.action == "approval.decide"
        ]
        assert len(final_audits) == 1
        assert final_audits[0].decision == winner.decision
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()
