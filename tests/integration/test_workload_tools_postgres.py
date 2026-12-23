"""M4-T13 integration tests: RAG tools via gateway on PostgreSQL, audited + limited."""

from __future__ import annotations

import os
import sqlite3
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
from agent_platform.mcp.adapters.rag import RagToolAdapter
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


def _seed_db(tmp_path) -> str:
    path = tmp_path / "workload.db"
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, tier TEXT);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, amount INTEGER);
        CREATE TABLE internal_notes (id INTEGER PRIMARY KEY, secret TEXT);
        INSERT INTO customers VALUES (1, 'An', 'gold'), (2, 'Binh', 'silver');
        INSERT INTO orders VALUES (10, 1, 120), (11, 1, 75), (12, 2, 40);
        INSERT INTO internal_notes VALUES (1, 'do-not-read');
        """
    )
    conn.commit()
    conn.close()
    return str(path)


class _FakeQueue:
    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        pass

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        pass

    def ping(self) -> bool:
        return True


def _call(client, run, token, tool_name, arguments, step):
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


def test_search_policy_and_query_sql_run_audited_and_limited_on_postgres(tmp_path):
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
        db_path = _seed_db(tmp_path)
        adapter = RagToolAdapter(
            db_path=db_path,
            allowed_tables={"orders", "customers"},
            max_rows=2,
            sql_timeout_seconds=1.0,
        )
        app = create_app(
            settings=settings,
            repository=repo,
            queue=_FakeQueue(),
            clock=clock,
            mcp_adapter=adapter,
        )
        client = TestClient(app)
        server = client.post(
            "/mcp/servers",
            json={
                "name": "rag-workload",
                "transport": "stdio",
                "endpoint": "in-process://rag-workload",
                "version": "1.0.0",
                "env_refs": [],
            },
        )
        assert server.status_code == 201, server.text
        server_id = server.json()["id"]
        discovered = client.post(f"/mcp/servers/{server_id}/discover")
        assert discovered.status_code == 200, discovered.text
        assert {tool["name"] for tool in discovered.json()["tools"]} == {
            "search_policy",
            "query_sql",
        }
        for tool_name in ("search_policy", "query_sql"):
            policy = client.post(
                "/policies",
                json={
                    "scope": {"tool": tool_name, "version": "1.0.0"},
                    "effect": "allow",
                    "conditions": {},
                    "priority": 100,
                },
            )
            assert policy.status_code == 201, policy.text

        service = RunService(repo, clock, settings)
        run = service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "pg rag workload"},
            idempotency_key=f"pg-rag-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = service.claim(run.id, worker_id="worker-test")
        assert claimed is not None and claimed.attempt_token is not None
        token = str(claimed.attempt_token)

        search = _call(
            client,
            run,
            token,
            "search_policy",
            {"query": "late delivery fee", "k": 2},
            1,
        )
        assert search.status_code == 200, search.text
        search_body = search.json()
        assert search_body["outcome"] == "succeeded"
        assert search_body["output"]["data"]["results"][0]["doc_id"] == "POL-001"

        clock.advance(1)
        query = _call(
            client,
            run,
            token,
            "query_sql",
            {"sql": "SELECT id, amount FROM orders ORDER BY id LIMIT 50"},
            2,
        )
        assert query.status_code == 200, query.text
        query_body = query.json()
        assert query_body["outcome"] == "succeeded"
        query_data = query_body["output"]["data"]
        assert query_data["row_count"] == 2
        assert query_data["truncated"] is True
        assert query_data["sql"].lower().endswith("limit 2")

        clock.advance(1)
        bad_limit = _call(
            client,
            run,
            token,
            "search_policy",
            {"query": "late delivery fee", "k": 11},
            3,
        )
        assert bad_limit.json()["outcome"] == "denied"
        assert bad_limit.json()["reason_code"] == "schema_invalid"

        clock.advance(1)
        write = _call(
            client, run, token, "query_sql", {"sql": "DELETE FROM orders"}, 4
        )
        assert write.json()["outcome"] == "failed"
        assert write.json()["reason_code"] == "query_rejected"
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3

        assert len(adapter.calls) == 3
        calls = repo.list_tool_calls(run_id=run.id)
        assert [call.tool_name for call in calls] == [
            "search_policy",
            "query_sql",
            "search_policy",
            "query_sql",
        ]
        assert [call.status for call in calls] == [
            "succeeded",
            "succeeded",
            "denied",
            "failed",
        ]
        audits = repo.list_audit_events(run_id=run.id)
        assert len(audits) == 4
        assert [audit.tool_name for audit in audits] == [
            "search_policy",
            "query_sql",
            "search_policy",
            "query_sql",
        ]
        assert [audit.decision for audit in audits] == [
            "allow",
            "allow",
            "deny",
            "error",
        ]
        assert [audit.reason_code for audit in audits] == [
            None,
            None,
            "schema_invalid",
            "query_rejected",
        ]
        assert all(audit.actor == "tool_gateway" for audit in audits)
        assert all(audit.action == "tool.call" for audit in audits)
        assert all(audit.run_id == run.id for audit in audits)
        assert all(audit.attempt_token == token for audit in audits)
        assert all(audit.tool_version == "1.0.0" for audit in audits)
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()
