"""M4-T14 integration tests: history/audit endpoints on PostgreSQL."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.api.app import create_app
from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.contracts import AuditEvent
from agent_platform.service.runs import RunService

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
QUERY_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
    "additionalProperties": False,
}
SQL_SCHEMA = {
    "type": "object",
    "properties": {"sql": {"type": "string"}},
    "required": ["sql"],
    "additionalProperties": False,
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
                "TRUNCATE TABLE run_events, approvals, audit_events, tool_calls, "
                "policy_rules, tool_definitions, mcp_servers, runs "
                "RESTART IDENTITY CASCADE"
            )
        )


class _FakeQueue:
    def __init__(self) -> None:
        self.resume_jobs: list[tuple[str, str]] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        pass

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        self.resume_jobs.append((run_id, approval_id or ""))

    def ping(self) -> bool:
        return True


def test_history_and_audit_endpoints_on_postgres_with_sanitisation():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        repo = SqlRepository(
            sessionmaker(bind=engine, expire_on_commit=False, future=True)
        )
        clock = FakeClock()
        settings = Settings.from_env()
        adapter = FakeToolAdapter()
        adapter.add_tool(
            "search_policy",
            lambda arguments: {"items": [{"text": "late fee"}]},
            input_schema=QUERY_SCHEMA,
            output_schema={"type": "object"},
            risk_class="read_only",
        )
        adapter.add_tool(
            "query_sql",
            lambda arguments: {"rows": []},
            input_schema=SQL_SCHEMA,
            output_schema={"type": "object"},
            risk_class="read_only",
        )
        queue = _FakeQueue()
        app = create_app(
            settings=settings,
            repository=repo,
            queue=queue,
            clock=clock,
            mcp_adapter=adapter,
        )
        client = TestClient(app)
        server = client.post(
            "/mcp/servers",
            json={
                "name": "audit-tools-pg",
                "transport": "stdio",
                "endpoint": "python -m audit_tools",
                "version": "1.0.0",
                "env_refs": [],
            },
        )
        assert server.status_code == 201, server.text
        server_id = server.json()["id"]
        discovered = client.post(f"/mcp/servers/{server_id}/discover")
        assert discovered.status_code == 200, discovered.text
        allow = client.post(
            "/policies",
            json={
                "scope": {"tool": "search_policy", "version": "1.0.0"},
                "effect": "allow",
                "conditions": {},
                "priority": 100,
            },
        )
        assert allow.status_code == 201, allow.text
        allow_rule = allow.json()
        approval_rule = client.post(
            "/policies",
            json={
                "scope": {"tool": "query_sql", "version": "1.0.0"},
                "effect": "require_approval",
                "conditions": {},
                "priority": 100,
            },
        )
        assert approval_rule.status_code == 201, approval_rule.text
        approval_rule_body = approval_rule.json()

        service = RunService(repo, clock, settings)
        run = service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "pg audit"},
            idempotency_key=f"pg-audit-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = service.claim(run.id, worker_id="worker-test")
        assert claimed is not None and claimed.attempt_token is not None
        token = str(claimed.attempt_token)

        def call(tool_name, arguments, step):
            return client.post(
                "/tool-calls",
                json={
                    "run_id": run.id,
                    "attempt_token": token,
                    "tool": {"name": tool_name, "version": "1.0.0"},
                    "arguments": arguments,
                    "step": step,
                },
            )

        clock.advance(1)
        success = call("search_policy", {"query": "late fee"}, 1)
        assert success.status_code == 200, success.text
        success_body = success.json()
        assert success_body["outcome"] == "succeeded"

        clock.advance(1)
        denied = call("search_policy", {"query": 123}, 2)
        assert denied.status_code == 200
        denied_body = denied.json()
        assert denied_body["outcome"] == "denied"
        assert denied_body["reason_code"] == "schema_invalid"

        clock.advance(1)
        pending = call("query_sql", {"sql": "SELECT 1"}, 3)
        assert pending.status_code == 202, pending.text
        pending_body = pending.json()
        approval_id = pending_body["approval_id"]

        clock.advance(1)
        decided = client.post(
            f"/approvals/{approval_id}/decide",
            json={"decision": "approve", "actor": "alice", "reason": "ok"},
        )
        assert decided.status_code == 200, decided.text
        assert queue.resume_jobs == [(run.id, approval_id)]

        clock.advance(1)
        injected = repo.create_audit_event(
            AuditEvent(
                id=str(uuid.uuid4()),
                ts=clock.now(),
                actor="alice@example.com",
                run_id=run.id,
                attempt_token=token,
                action="tool.call",
                tool_name="search_policy",
                tool_version="1.0.0",
                decision="deny",
                reason_code="tool_not_allowed",
                approval_id=None,
                latency_ms=2,
                meta={
                    "password": "hunter2",
                    "note": "Authorization: Bearer super.secret",
                    "contact": "bob@example.com",
                },
            )
        )

        history_response = client.get(f"/runs/{run.id}/tool-calls")
        assert history_response.status_code == 200, history_response.text
        history = history_response.json()
        assert history["run_id"] == run.id
        assert history["count"] == 3
        assert [item["step"] for item in history["items"]] == [1, 2, 3]
        first, second, third = history["items"]
        assert first["status"] == "succeeded"
        assert first["policy_rule_id"] == allow_rule["id"]
        assert first["policy_rule_version"] == 1
        assert first["policy_effect"] == "allow"
        assert first["result_summary"]["status"] == "ok"
        assert first["audit_id"] == success_body["audit_id"]
        assert second["status"] == "denied"
        assert second["reason_code"] == "schema_invalid"
        assert third["status"] == "awaiting_approval"
        assert third["approval_id"] == approval_id
        assert third["policy_rule_id"] == approval_rule_body["id"]
        assert third["policy_effect"] == "require_approval"

        # Defensive read-time sanitisation on persisted summary fields.
        repo.update_tool_call(
            success_body["tool_call_id"],
            result_summary={
                "status": "ok",
                "password": "hunter2",
                "note": "Bearer secret-token-value and bob@example.com",
            },
        )
        sanitized_history = client.get(f"/runs/{run.id}/tool-calls")
        assert sanitized_history.status_code == 200
        summary = sanitized_history.json()["items"][0]["result_summary"]
        assert summary["password"] == "[REDACTED]"
        assert "[REDACTED]" in summary["note"]
        assert "[REDACTED_EMAIL]" in summary["note"]
        assert "secret-token-value" not in sanitized_history.text
        assert "bob@example.com" not in sanitized_history.text

        audit_response = client.get("/audit", params={"run_id": run.id})
        assert audit_response.status_code == 200, audit_response.text
        audit = audit_response.json()
        assert audit["count"] == 5
        assert [event["action"] for event in audit["items"]] == [
            "tool.call",
            "tool.call",
            "tool.call",
            "approval.decide",
            "tool.call",
        ]
        for event in audit["items"]:
            assert event["run_id"] == run.id
            assert event["attempt_token"] == token
            assert event["actor"] and event["action"]
            assert "decision" in event and "reason_code" in event
            assert event["tool_name"] and event["tool_version"] == "1.0.0"

        assert audit["items"][0]["decision"] == "allow"
        assert audit["items"][0]["reason_code"] is None
        assert audit["items"][0]["actor"] == "tool_gateway"
        assert audit["items"][0]["tool_name"] == "search_policy"
        assert audit["items"][1]["decision"] == "deny"
        assert audit["items"][1]["reason_code"] == "schema_invalid"
        assert audit["items"][2]["decision"] == "require_approval"
        assert audit["items"][2]["reason_code"] == "approval_required"
        assert audit["items"][2]["approval_id"] == approval_id
        assert audit["items"][3]["actor"] == "alice"
        assert audit["items"][3]["decision"] == "approve"
        assert audit["items"][3]["approval_id"] == approval_id
        last = audit["items"][4]
        assert last["id"] == injected.id
        assert last["actor"] == "[REDACTED_EMAIL]"
        assert last["meta"]["password"] == "[REDACTED]"
        assert last["meta"]["contact"] == "[REDACTED_EMAIL]"
        assert "hunter2" not in audit_response.text
        assert "super.secret" not in audit_response.text
        assert "bob@example.com" not in audit_response.text
        assert "alice@example.com" not in audit_response.text

        all_audit = client.get("/audit")
        assert all_audit.status_code == 200
        assert all_audit.json()["count"] == 5

        unknown = client.get(f"/runs/{uuid.uuid4()}/tool-calls")
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "run_not_found"
        bad_audit = client.get("/audit", params={"run_id": "not-a-uuid"})
        assert bad_audit.status_code == 404
        assert bad_audit.json()["error"]["code"] == "run_not_found"
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()
