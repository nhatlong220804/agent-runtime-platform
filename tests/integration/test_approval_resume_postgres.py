"""M4-T10 integration tests: persisted run state migration and approval resume on PostgreSQL."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import QueueUnavailable
from agent_platform.domain.status import RunStatus
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.gateway import ToolGateway
from agent_platform.mcp.registry import McpRegistry
from agent_platform.policy.approvals import ApprovalService
from agent_platform.policy.contracts import PolicyRule
from agent_platform.service.runs import RunService
from agent_platform.worker.tool_runner import ToolCallingRunner
from agent_platform.worker.worker import Worker

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
QUERY_SQL_SCHEMA = {
    "type": "object",
    "properties": {"sql": {"type": "string"}},
    "required": ["sql"],
}
SEARCH_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}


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
                "TRUNCATE TABLE approvals, audit_events, tool_calls, policy_rules, "
                "tool_definitions, mcp_servers, runs RESTART IDENTITY CASCADE"
            )
        )


class _FakeQueue:
    def __init__(self) -> None:
        self.resume_jobs: list[tuple[str, str]] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        pass

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        if approval_id is None:
            raise QueueUnavailable("missing approval id")
        self.resume_jobs.append((run_id, approval_id))

    def ping(self) -> bool:
        return True


def _rule(tool_name: str, effect: str, *, priority: int = 100) -> PolicyRule:
    return PolicyRule(
        id=str(uuid.uuid4()),
        rule_version=1,
        tool_name=tool_name,
        tool_version="1.0.0",
        effect=effect,
        conditions={},
        priority=priority,
        enabled=True,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        created_by="admin",
    )


def test_m4_resume_migration_adds_and_removes_runs_state_on_postgres():
    cfg = _config()
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        command.upgrade(cfg, "head")
        columns = {c["name"]: c for c in inspect(engine).get_columns("runs")}
        assert "state" in columns
        assert columns["state"]["nullable"] is False
        command.downgrade(cfg, "0007_m4_approvals")
        columns = {c["name"]: c for c in inspect(engine).get_columns("runs")}
        assert "state" not in columns
        command.upgrade(cfg, "head")
        assert "state" in {c["name"] for c in inspect(engine).get_columns("runs")}
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            engine.dispose()


def test_tool_script_blocks_decide_approve_and_resumes_once_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
        clock = FakeClock()
        settings = Settings.from_env()
        adapter = FakeToolAdapter()
        adapter.add_tool(
            "query_sql",
            lambda arguments: {"rows": [{"answer": 1}], "sql": arguments["sql"]},
            input_schema=QUERY_SQL_SCHEMA,
            output_schema={"type": "object"},
            risk_class="read_only",
        )
        adapter.add_tool(
            "search_policy",
            lambda arguments: {"query": arguments["query"], "items": [{"id": "p1"}]},
            input_schema=SEARCH_SCHEMA,
            output_schema={"type": "object"},
            risk_class="read_only",
        )
        registry = McpRegistry(repo, adapter=adapter, clock=clock)
        server = registry.register_server(
            name="policy-tools",
            transport="stdio",
            endpoint="python -m policy_tools",
            version="1.0.0",
        )
        registry.discover_server(server.id)
        repo.create_policy_rule(_rule("query_sql", "allow"))
        repo.create_policy_rule(_rule("search_policy", "require_approval"))
        queue = _FakeQueue()
        approvals = ApprovalService(repo, clock, queue=queue)
        runs = RunService(repo, clock, settings)
        gateway = ToolGateway(
            repo,
            adapter,
            clock,
            approval_service=approvals,
            run_service=runs,
        )
        worker = Worker(
            repo,
            clock,
            settings,
            runner=ToolCallingRunner(gateway),
            worker_id="worker-pg-resume",
        )
        run = runs.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={
                "message": "pg resume",
                "tool_calls": [
                    {
                        "tool": {"name": "query_sql", "version": "1.0.0"},
                        "arguments": {"sql": "SELECT 1"},
                    },
                    {
                        "tool": {"name": "search_policy", "version": "1.0.0"},
                        "arguments": {"query": "late fee"},
                    },
                ],
            },
            idempotency_key=f"pg-resume-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        assert repo.get_run(run.id).state == {}

        first = worker.process_run(run.id)
        assert first.outcome == "blocked"
        assert [call["tool_name"] for call in adapter.calls] == ["query_sql"]

        blocked = repo.get_run(run.id)
        assert blocked.status is RunStatus.BLOCKED
        assert blocked.attempt == 1
        token = blocked.attempt_token
        assert token is not None
        assert blocked.lease_owner is None and blocked.lease_expires_at is None
        assert blocked.state["step_cursor"] == 2
        pending_call_id = blocked.state["pending_tool_call_id"]
        approval_id = blocked.state["approval_id"]
        calls = repo.list_tool_calls(run_id=run.id)
        assert [call.status for call in calls] == ["succeeded", "awaiting_approval"]
        assert calls[1].id == pending_call_id
        approval = repo.get_approval(approval_id)
        assert approval is not None and approval.status == "pending"

        clock.advance(1)
        decided = approvals.decide(
            approval_id, decision="approve", actor="alice", reason="ok"
        )
        assert decided.status == "approved"
        assert decided.attempt_token == token
        assert queue.resume_jobs == [(run.id, approval_id)]

        clock.advance(1)
        resumed = worker.resume_run(run.id, approval_id=approval_id)
        assert resumed.outcome == "succeeded"
        assert [call["tool_name"] for call in adapter.calls] == [
            "query_sql",
            "search_policy",
        ]

        final = repo.get_run(run.id)
        assert final.status is RunStatus.SUCCEEDED
        assert final.attempt == 1
        assert final.attempt_token is None
        assert final.lease_owner is None and final.lease_expires_at is None
        assert final.output["steps_completed"] == 2
        assert final.output["resumed_from_step"] == 2
        assert final.state["step_cursor"] == 3
        assert "pending_tool_call_id" not in final.state
        assert "approval_id" not in final.state

        calls = repo.list_tool_calls(run_id=run.id)
        assert [call.status for call in calls] == ["succeeded", "succeeded"]
        assert calls[1].id == pending_call_id
        assert calls[1].approval_id == approval_id
        used = repo.get_approval(approval_id)
        assert used is not None
        assert used.used_at is not None
        assert used.used_by_tool_call_id == pending_call_id

        events, _ = repo.list_events(run.id, limit=100)
        assert [event.type for event in events] == [
            "run.created",
            "run.queued",
            "run.started",
            "approval.requested",
            "run.resumed",
            "run.succeeded",
        ]
        audits = repo.list_audit_events(run_id=run.id)
        tool_audits = [audit for audit in audits if audit.action == "tool.call"]
        assert len(audits) == 4 and len(tool_audits) == 3
        assert [audit.decision for audit in tool_audits].count("allow") == 2
        assert [audit.decision for audit in tool_audits].count("require_approval") == 1
        decision_audits = [
            audit for audit in audits if audit.action == "approval.decide"
        ]
        assert len(decision_audits) == 1
        assert decision_audits[0].decision == "approve"
        assert decision_audits[0].approval_id == approval_id
        resumed_audit = next(
            audit
            for audit in tool_audits
            if audit.decision == "allow" and audit.approval_id == approval_id
        )
        assert resumed_audit.tool_name == "search_policy"
        assert resumed_audit.meta["step"] == 2
        assert resumed_audit.meta["status"] == "succeeded"

        # Duplicate resume delivery is skipped; no extra calls or events.
        assert worker.resume_run(run.id, approval_id=approval_id).outcome == "skipped"
        assert [call["tool_name"] for call in adapter.calls] == [
            "query_sql",
            "search_policy",
        ]
        events_after, total_after = repo.list_events(run.id, limit=100)
        assert total_after == len(events_after) == 6
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()
