"""M4-T13 API tests: search_policy and query_sql through the gateway with limits."""

from __future__ import annotations

import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient

from agent_platform.api.app import create_app
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.mcp.adapters.rag import RagToolAdapter
from agent_platform.service.runs import RunService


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


class WorkloadEnv:
    def __init__(self, test_settings, tmp_path, *, sql_timeout_seconds=1.0):
        self.settings = test_settings
        self.clock = FakeClock()
        self.repo = InMemoryRepository()
        db_path = _seed_db(tmp_path)
        self.adapter = RagToolAdapter(
            db_path=db_path,
            allowed_tables={"orders", "customers"},
            sql_timeout_seconds=sql_timeout_seconds,
        )
        self.db_path = db_path
        self.app = create_app(
            settings=test_settings,
            repository=self.repo,
            clock=self.clock,
            mcp_adapter=self.adapter,
        )
        self.client = TestClient(self.app)
        self.service = RunService(self.repo, self.clock, test_settings)
        server = self.client.post(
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
        self.server = server.json()
        discovered = self.client.post(f"/mcp/servers/{self.server['id']}/discover")
        assert discovered.status_code == 200, discovered.text
        for tool_name in ("search_policy", "query_sql"):
            policy = self.client.post(
                "/policies",
                json={
                    "scope": {"tool": tool_name, "version": "1.0.0"},
                    "effect": "allow",
                    "conditions": {},
                    "priority": 100,
                },
            )
            assert policy.status_code == 201, policy.text

    def new_running_run(self):
        run = self.service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "rag workload"},
            idempotency_key=f"rag-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = self.service.claim(run.id, worker_id="worker-test")
        assert claimed is not None and claimed.attempt_token is not None
        return claimed

    def call(self, run, tool_name, arguments, *, step=1):
        return self.client.post(
            "/tool-calls",
            json={
                "run_id": run.id,
                "attempt_token": run.attempt_token,
                "tool": {"name": tool_name, "version": "1.0.0"},
                "arguments": arguments,
                "step": step,
            },
        )


@pytest.fixture
def workload_env(test_settings, tmp_path):
    return WorkloadEnv(test_settings, tmp_path)


def _audits(env, run_id):
    return env.repo.list_audit_events(run_id=run_id)


def test_search_policy_and_query_sql_succeed_audited_with_replay_rejected(
    workload_env,
):
    env = workload_env
    run = env.new_running_run()

    search = env.call(
        run, "search_policy", {"query": "late delivery fee", "k": 2}, step=1
    )
    assert search.status_code == 200, search.text
    search_body = search.json()
    assert search_body["outcome"] == "succeeded"
    search_data = search_body["output"]["data"]
    assert search_data["results"][0]["doc_id"] == "POL-001"
    assert search_data["citations"][0]["doc_id"] == "POL-001"
    assert search_body["output"]["tool"] == {
        "name": "search_policy",
        "version": "1.0.0",
    }

    env.clock.advance(1)
    query = env.call(
        run,
        "query_sql",
        {"sql": "SELECT id, amount FROM orders ORDER BY id"},
        step=2,
    )
    assert query.status_code == 200, query.text
    query_body = query.json()
    assert query_body["outcome"] == "succeeded"
    query_data = query_body["output"]["data"]
    assert query_data["columns"] == ["id", "amount"]
    assert query_data["row_count"] == 3
    assert query_data["rows"][0] == {"id": 10, "amount": 120}
    assert query_data["sql"].lower().endswith("limit 200")

    audits = _audits(env, run.id)
    assert len(audits) == 2
    assert [audit.tool_name for audit in audits] == ["search_policy", "query_sql"]
    for audit in audits:
        assert audit.actor == "tool_gateway"
        assert audit.action == "tool.call"
        assert audit.decision == "allow"
        assert audit.reason_code is None
        assert audit.tool_version == "1.0.0"
        assert audit.approval_id is None
        assert audit.meta["rule_version"] == 1
        assert audit.meta["policy_rule_id"]
        assert audit.meta["outcome"] == "succeeded"
    assert [audit.meta["step"] for audit in audits] == [1, 2]

    calls = env.repo.list_tool_calls(run_id=run.id)
    assert [call.status for call in calls] == ["succeeded", "succeeded"]
    assert all(call.tool_version == "1.0.0" for call in calls)
    assert all(call.result_summary["status"] == "ok" for call in calls)
    assert len(env.adapter.calls) == 2

    env.clock.advance(1)
    replay = env.call(
        run, "search_policy", {"query": "late delivery fee", "k": 2}, step=1
    )
    assert replay.status_code == 200
    assert replay.json()["outcome"] == "denied"
    assert replay.json()["reason_code"] == "replay_rejected"
    assert len(env.adapter.calls) == 2
    assert len(_audits(env, run.id)) == 3


def test_workload_tools_schema_and_sql_limits_enforced_before_or_at_adapter(
    workload_env,
):
    env = workload_env
    run = env.new_running_run()

    oversized_query = env.call(
        run, "search_policy", {"query": "x" * 513}, step=1
    )
    assert oversized_query.status_code == 200
    body = oversized_query.json()
    assert body["outcome"] == "denied"
    assert body["reason_code"] == "schema_invalid"
    assert len(env.adapter.calls) == 0

    env.clock.advance(1)
    bad_k = env.call(run, "search_policy", {"query": "late fee", "k": 11}, step=2)
    assert bad_k.json()["outcome"] == "denied"
    assert bad_k.json()["reason_code"] == "schema_invalid"
    assert len(env.adapter.calls) == 0

    env.clock.advance(1)
    write = env.call(
        run, "query_sql", {"sql": "DELETE FROM orders"}, step=3
    )
    assert write.status_code == 200
    write_body = write.json()
    assert write_body["outcome"] == "failed"
    assert write_body["reason_code"] == "query_rejected"
    assert write_body["output"]["status"] == "error"
    assert write_body["output"]["error_code"] == "query_rejected"
    assert len(env.adapter.calls) == 1

    env.clock.advance(1)
    hidden = env.call(
        run, "query_sql", {"sql": "SELECT * FROM internal_notes"}, step=4
    )
    assert hidden.json()["outcome"] == "failed"
    assert hidden.json()["reason_code"] == "query_rejected"

    with sqlite3.connect(env.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3

    audits = _audits(env, run.id)
    assert [audit.decision for audit in audits] == ["deny", "deny", "error", "error"]
    assert audits[2].reason_code == "query_rejected"
    assert audits[2].tool_name == "query_sql"


def test_query_sql_statement_timeout_becomes_gateway_timeout(test_settings, tmp_path):
    env = WorkloadEnv(test_settings, tmp_path, sql_timeout_seconds=0.02)
    run = env.new_running_run()
    heavy = (
        "WITH RECURSIVE cnt(x) AS ("
        "SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 50000000"
        ") SELECT SUM(x) FROM cnt"
    )
    response = env.call(run, "query_sql", {"sql": heavy})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["outcome"] == "failed"
    assert body["reason_code"] == "timeout"
    assert body["output"]["error_code"] == "timeout"
    audits = _audits(env, run.id)
    assert len(audits) == 1
    assert audits[0].decision == "error"
    assert audits[0].reason_code == "timeout"
