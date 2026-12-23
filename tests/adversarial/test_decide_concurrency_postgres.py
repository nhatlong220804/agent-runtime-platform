"""M4-T15 adversarial row: concurrent conflicting approval decisions on PostgreSQL."""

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
from agent_platform.domain.errors import ApprovalConflict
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
                "TRUNCATE TABLE run_events, approvals, audit_events, tool_calls, "
                "policy_rules, tool_definitions, mcp_servers, runs "
                "RESTART IDENTITY CASCADE"
            )
        )


def test_matrix_two_concurrent_conflicting_decisions_first_wins_second_409():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        repo = SqlRepository(
            sessionmaker(bind=engine, expire_on_commit=False, future=True)
        )
        clock = FakeClock()
        runs = RunService(repo, clock, Settings.from_env())
        approvals = ApprovalService(repo, clock)
        run = runs.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "concurrent decide adversarial"},
            idempotency_key=f"adv-concurrent-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = runs.claim(run.id, worker_id="worker-adversarial")
        assert claimed is not None and claimed.attempt_token is not None
        call = repo.create_tool_call(
            ToolCall(
                id=str(uuid.uuid4()),
                run_id=run.id,
                attempt_token=str(claimed.attempt_token),
                step=1,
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
        approval = repo.create_approval(
            Approval(
                id=str(uuid.uuid4()),
                tool_call_id=call.id,
                run_id=run.id,
                attempt_token=str(claimed.attempt_token),
                reason="policy requires approval for search_policy@1.0.0",
                decision=None,
                decided_by=None,
                decision_reason=None,
                decided_at=None,
                expires_at=clock.now() + timedelta(seconds=60),
                status="pending",
            )
        )
        barrier = threading.Barrier(2)

        def decide(decision: str, actor: str, reason: str):
            barrier.wait()
            try:
                return ("ok", approvals.decide(
                    approval.id,
                    decision=decision,
                    actor=actor,
                    reason=reason,
                ))
            except ApprovalConflict as exc:
                return ("conflict", exc)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(decide, "approve", "alice", "yes"),
                pool.submit(decide, "deny", "bob", "no"),
            ]
            results = [future.result() for future in futures]

        assert sorted(kind for kind, _ in results) == ["conflict", "ok"]
        conflict = next(value for kind, value in results if kind == "conflict")
        assert conflict.code == "decision_conflict"
        assert conflict.http_status == 409
        winner = next(value for kind, value in results if kind == "ok")
        final = repo.get_approval(approval.id)
        assert final is not None
        assert final.status == winner.status
        assert final.decision == winner.decision
        assert final.decided_by == winner.decided_by
        audit_rows = [
            audit
            for audit in repo.list_audit_events(run_id=run.id)
            if audit.action == "approval.decide"
        ]
        assert len(audit_rows) == 1
        assert audit_rows[0].decision == winner.decision
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()
