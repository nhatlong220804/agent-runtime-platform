"""M4-T05 integration tests: gateway tables migration + policy/audit/tool-call persistence on PG."""

from __future__ import annotations

import os
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import ApprovalExists, PolicyRuleNotFound
from agent_platform.domain.status import RunStatus
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.gateway import ToolGateway
from agent_platform.mcp.registry import McpRegistry
from agent_platform.policy.contracts import PolicyRule
from agent_platform.policy.enums import PolicyEffect
from agent_platform.policy.service import PolicyService
from agent_platform.service.runs import RunService

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
QUERY_SCHEMA = {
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
                "tool_definitions, mcp_servers RESTART IDENTITY CASCADE"
            )
        )


def test_m4_tool_calls_migration_upgrade_downgrade_is_clean_on_postgres():
    cfg = _config()
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert {"tool_calls", "audit_events"} <= set(insp.get_table_names())
        call_columns = {c["name"] for c in insp.get_columns("tool_calls")}
        assert {
            "id",
            "run_id",
            "attempt_token",
            "step",
            "tool_name",
            "tool_version",
            "args_hash",
            "args_summary",
            "status",
            "policy_rule_id",
            "reason_code",
            "started_at",
            "finished_at",
            "latency_ms",
            "output_bytes",
            "result_summary",
            "error_code",
            "audit_id",
        } <= call_columns
        unique = {
            uc["name"]: uc for uc in insp.get_unique_constraints("tool_calls")
        }
        assert unique["uq_tool_calls_run_attempt_step"]["column_names"] == [
            "run_id",
            "attempt_token",
            "step",
        ]
        audit_columns = {c["name"] for c in insp.get_columns("audit_events")}
        assert {
            "id",
            "ts",
            "actor",
            "run_id",
            "attempt_token",
            "action",
            "tool_name",
            "tool_version",
            "decision",
            "reason_code",
            "approval_id",
            "latency_ms",
            "meta",
        } <= audit_columns

        command.downgrade(cfg, "0005_m4_registry")
        insp = inspect(engine)
        assert "tool_calls" not in insp.get_table_names()
        assert "audit_events" not in insp.get_table_names()
        assert "mcp_servers" in insp.get_table_names()
        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert {"tool_calls", "audit_events"} <= set(insp.get_table_names())
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            engine.dispose()


def test_gateway_persists_tool_calls_policy_and_audit_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
        clock = FakeClock()
        settings = Settings.from_env()
        service = RunService(repo, clock, settings)
        adapter = FakeToolAdapter()
        adapter.add_tool(
            "search_policy",
            lambda arguments: {"query": arguments["query"], "items": [1]},
            input_schema=QUERY_SCHEMA,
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
        rule = repo.create_policy_rule(
            PolicyRule(
                id=str(uuid.uuid4()),
                rule_version=1,
                tool_name="search_policy",
                tool_version="1.0.0",
                effect="allow",
                conditions={},
                priority=100,
                enabled=True,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                created_by="admin",
            )
        )
        assert [r.id for r in repo.list_policy_rules(enabled=True, tool_name="search_policy")] == [
            rule.id
        ]
        run = service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "pg"},
            idempotency_key=f"pg-gateway-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = service.claim(run.id, worker_id="worker-pg")
        assert claimed is not None
        gateway = ToolGateway(repo, adapter=adapter, clock=clock)

        result = gateway.handle_tool_call(
            run_id=run.id,
            attempt_token=str(claimed.attempt_token),
            tool_name="search_policy",
            tool_version="1.0.0",
            arguments={"query": "late fee"},
            step=1,
        )
        assert result.status_code == 200
        assert result.body["outcome"] == "succeeded"
        call_id = result.body["tool_call_id"]
        stored = repo.get_tool_call(call_id)
        assert stored is not None and stored.policy_rule_id == rule.id
        assert stored.result_summary["status"] == "ok"
        assert stored.result_summary["truncated"] is False
        assert stored.result_summary["error_code"] is None
        assert stored.output_bytes == result.body["output"]["output_bytes"]
        assert repo.get_tool_call_by_step(run.id, claimed.attempt_token, 1).id == call_id
        assert [c.id for c in repo.list_tool_calls(run_id=run.id)] == [call_id]
        audits = repo.list_audit_events(run_id=run.id)
        assert len(audits) == 1 and audits[0].decision == "allow"

        replay = gateway.handle_tool_call(
            run_id=run.id,
            attempt_token=str(claimed.attempt_token),
            tool_name="search_policy",
            tool_version="1.0.0",
            arguments={"query": "late fee"},
            step=1,
        )
        assert replay.body["outcome"] == "denied"
        assert replay.body["reason_code"] == "replay_rejected"
        assert len(adapter.calls) == 1
        assert len(repo.list_audit_events(run_id=run.id)) == 2
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()


def test_policy_service_versioning_conditions_and_fail_closed_persist_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
        clock = FakeClock()
        policies = PolicyService(repo, clock)

        first = policies.create_rule(
            tool_name="search_policy",
            tool_version="1.0.0",
            effect="allow",
            conditions={"arg_max_length": {"query": 20}},
            priority=100,
            enabled=True,
            actor="alice",
        )
        assert first.rule_version == 1 and first.created_by == "alice"
        assert repo.get_policy_rule(first.id) == first
        with pytest.raises(PolicyRuleNotFound):
            repo.supersede_policy_rule(str(uuid.uuid4()), first)

        updated = policies.update_rule(first.id, effect="deny", priority=50, actor="bob")
        assert updated.id != first.id
        assert updated.rule_version == 2
        assert updated.effect == "deny" and updated.priority == 50
        assert updated.conditions == {"arg_max_length": {"query": 20}}
        old = repo.get_policy_rule(first.id)
        assert old is not None and old.enabled is False and old.effect == "allow"
        enabled = repo.list_policy_rules(enabled=True, tool_name="search_policy")
        assert [rule.id for rule in enabled] == [updated.id]

        default_scope = repo.create_policy_rule(
            PolicyRule(
                id=str(uuid.uuid4()),
                rule_version=1,
                tool_name="search_policy",
                tool_version=None,
                effect="allow",
                conditions={"arg_keys": ["query"]},
                priority=10,
                enabled=True,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                created_by="admin",
            )
        )
        decision = policies.evaluate(
            tool_name="search_policy",
            tool_version="1.0.0",
            arguments={"query": "late fee"},
            risk_class="read_only",
        )
        assert decision.effect is PolicyEffect.DENY
        assert decision.rule_id == updated.id
        assert decision.rule_version == 2

        adapter = FakeToolAdapter()
        adapter.add_tool(
            "search_policy",
            lambda arguments: {"query": arguments["query"]},
            input_schema=QUERY_SCHEMA,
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
        runs = RunService(repo, clock, Settings.from_env())
        run = runs.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "pg policy"},
            idempotency_key=f"pg-policy-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = runs.claim(run.id, worker_id="worker-pg")
        assert claimed is not None
        gateway = ToolGateway(repo, adapter=adapter, clock=clock, policy_service=policies)
        result = gateway.handle_tool_call(
            run_id=run.id,
            attempt_token=str(claimed.attempt_token),
            tool_name="search_policy",
            tool_version="1.0.0",
            arguments={"query": "late fee"},
            step=1,
        )
        assert result.body["outcome"] == "denied"
        assert result.body["reason_code"] == "tool_not_allowed"
        call = repo.get_tool_call(result.body["tool_call_id"])
        assert call.status == "denied_by_policy"
        assert call.policy_rule_id == updated.id
        audit = repo.list_audit_events(run_id=run.id)[0]
        assert audit.decision == "deny" and audit.reason_code == "tool_not_allowed"
        assert audit.meta["policy_rule_id"] == updated.id
        assert audit.meta["rule_version"] == 2
        assert adapter.calls == []
        assert default_scope.id  # lower-priority allow never overrides the deny

        # Malformed stored conditions fail closed against the real database row.
        broken = repo.create_policy_rule(
            PolicyRule(
                id=str(uuid.uuid4()),
                rule_version=3,
                tool_name="query_sql",
                tool_version="1.0.0",
                effect="allow",
                conditions={"unsupported_operator": True},
                priority=100,
                enabled=True,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                created_by="admin",
            )
        )
        failed = policies.evaluate(
            tool_name="query_sql",
            tool_version="1.0.0",
            arguments={"sql": "SELECT 1"},
            risk_class="read_only",
        )
        assert failed.effect is PolicyEffect.DENY
        assert failed.reason_code.value == "policy_unavailable"
        assert failed.rule_id is None and broken.id
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()


def test_m4_approvals_migration_and_gateway_suspend_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        insp = inspect(engine)
        assert "approvals" in insp.get_table_names()
        approval_columns = {c["name"] for c in insp.get_columns("approvals")}
        assert {
            "id",
            "tool_call_id",
            "run_id",
            "attempt_token",
            "reason",
            "decision",
            "decided_by",
            "decision_reason",
            "decided_at",
            "expires_at",
            "status",
            "used_at",
            "used_by_tool_call_id",
        } <= approval_columns
        unique = {uc["name"]: uc for uc in insp.get_unique_constraints("approvals")}
        assert unique["uq_approvals_tool_call_id"]["column_names"] == ["tool_call_id"]
        checks = {ck["name"]: ck for ck in insp.get_check_constraints("approvals")}
        assert "pending" in checks["ck_approvals_status"]["sqltext"]
        assert "stale" in checks["ck_approvals_status"]["sqltext"]
        assert "approve" in checks["ck_approvals_decision"]["sqltext"]
        approval_fks = {fk["name"]: fk for fk in insp.get_foreign_keys("approvals")}
        assert approval_fks["fk_approvals_tool_call_id_tool_calls"]["referred_table"] == (
            "tool_calls"
        )
        assert approval_fks["fk_approvals_run_id_runs"]["referred_table"] == "runs"
        call_columns = {c["name"] for c in insp.get_columns("tool_calls")}
        assert "approval_id" in call_columns
        call_fks = {fk["name"]: fk for fk in insp.get_foreign_keys("tool_calls")}
        assert call_fks["fk_tool_calls_approval_id_approvals"]["referred_table"] == (
            "approvals"
        )

        command.downgrade(cfg, "0006_m4_tool_calls")
        insp = inspect(engine)
        assert "approvals" not in insp.get_table_names()
        call_columns = {c["name"] for c in insp.get_columns("tool_calls")}
        assert "approval_id" not in call_columns
        command.upgrade(cfg, "head")
        assert "approvals" in inspect(engine).get_table_names()

        _truncate(engine)
        repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
        clock = FakeClock()
        settings = Settings.from_env()
        runs = RunService(repo, clock, settings)
        adapter = FakeToolAdapter()
        adapter.add_tool(
            "search_policy",
            lambda arguments: {"query": arguments["query"]},
            input_schema=QUERY_SCHEMA,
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
        rule = repo.create_policy_rule(
            PolicyRule(
                id=str(uuid.uuid4()),
                rule_version=1,
                tool_name="search_policy",
                tool_version="1.0.0",
                effect="require_approval",
                conditions={},
                priority=100,
                enabled=True,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                created_by="admin",
            )
        )
        run = runs.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "pg approval"},
            idempotency_key=f"pg-approval-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = runs.claim(run.id, worker_id="worker-pg")
        assert claimed is not None and claimed.attempt_token is not None
        clock.advance(5)
        requested_at = clock.now()
        gateway = ToolGateway(repo, adapter=adapter, clock=clock)

        result = gateway.handle_tool_call(
            run_id=run.id,
            attempt_token=str(claimed.attempt_token),
            tool_name="search_policy",
            tool_version="1.0.0",
            arguments={"query": "late fee"},
            step=1,
        )
        assert result.status_code == 202, result.body
        body = result.body
        assert body["outcome"] == "awaiting_approval"
        assert body["reason_code"] == "approval_required"
        assert adapter.calls == []

        call = repo.get_tool_call(body["tool_call_id"])
        assert call is not None
        assert call.status == "awaiting_approval"
        assert call.reason_code == "approval_required"
        assert call.policy_rule_id == rule.id
        assert call.approval_id == body["approval_id"]
        assert call.started_at is None and call.result_summary is None

        approval = repo.get_approval(body["approval_id"])
        assert approval is not None
        assert approval.tool_call_id == call.id
        assert approval.run_id == run.id
        assert approval.attempt_token == str(claimed.attempt_token)
        assert approval.status == "pending"
        assert approval.decision is None and approval.decided_at is None
        assert approval.used_at is None and approval.used_by_tool_call_id is None
        assert approval.reason == "policy requires approval for search_policy@1.0.0"
        assert approval.expires_at == requested_at + timedelta(seconds=86_400)
        assert repo.get_approval_by_tool_call(call.id) == approval
        assert repo.list_approvals(status="pending", run_id=run.id) == [approval]

        duplicate = replace(approval, id=str(uuid.uuid4()))
        with pytest.raises(ApprovalExists):
            repo.create_approval(duplicate)

        run_after = repo.get_run(run.id)
        assert run_after is not None
        assert run_after.status is RunStatus.BLOCKED
        assert run_after.attempt_token == claimed.attempt_token
        assert run_after.lease_owner is None and run_after.lease_expires_at is None
        assert run_after.row_version == claimed.row_version + 1

        events, total = repo.list_events(run.id, limit=100)
        assert total == 4 and len(events) == 4
        assert [event.type for event in events] == [
            "run.created",
            "run.queued",
            "run.started",
            "approval.requested",
        ]
        event = events[-1]
        assert event.from_status is RunStatus.RUNNING
        assert event.to_status is RunStatus.BLOCKED
        assert event.code == "approval_required"
        assert event.details == {
            "approval_id": approval.id,
            "tool_call_id": call.id,
            "tool_name": "search_policy",
            "tool_version": "1.0.0",
            "step": 1,
            "expires_at": approval.expires_at.isoformat(),
        }

        audits = repo.list_audit_events(run_id=run.id)
        assert len(audits) == 1
        assert audits[0].decision == "require_approval"
        assert audits[0].reason_code == "approval_required"
        assert audits[0].approval_id == approval.id
        assert audits[0].meta["policy_rule_id"] == rule.id
        assert audits[0].meta["rule_version"] == 1
        assert audits[0].meta["outcome"] == "awaiting_approval"
        assert audits[0].meta["status"] == "awaiting_approval"

        duplicate_call = gateway.handle_tool_call(
            run_id=run.id,
            attempt_token=str(claimed.attempt_token),
            tool_name="search_policy",
            tool_version="1.0.0",
            arguments={"query": "late fee"},
            step=1,
        )
        assert duplicate_call.status_code == 409
        assert duplicate_call.body["outcome"] == "denied"
        assert duplicate_call.body["reason_code"] == "run_not_running"
        assert adapter.calls == []
        assert len(repo.list_approvals(run_id=run.id)) == 1
        assert len(repo.list_tool_calls(run_id=run.id)) == 1

        stale = repo.update_approval(approval.id, status="stale")
        assert stale is not None and stale.status == "stale"
        assert repo.list_approvals(status="pending", run_id=run.id) == []
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()
