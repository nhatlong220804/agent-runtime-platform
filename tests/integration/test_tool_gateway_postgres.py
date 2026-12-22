"""M4-T05 integration tests: gateway tables migration + policy/audit/tool-call persistence on PG."""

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
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.gateway import ToolGateway
from agent_platform.mcp.registry import McpRegistry
from agent_platform.policy.contracts import PolicyRule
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
                "TRUNCATE TABLE audit_events, tool_calls, policy_rules, tool_definitions, "
                "mcp_servers RESTART IDENTITY CASCADE"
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
