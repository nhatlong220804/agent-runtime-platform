"""M4-T14 API tests: tool-call history and sanitised audit query."""

from __future__ import annotations

import json
import types
import uuid

import pytest
from fastapi.testclient import TestClient

from agent_platform.api.app import create_app
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.contracts import AuditEvent
from agent_platform.service.runs import RunService

SEARCH_SCHEMA = {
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


@pytest.fixture
def audit_env(test_settings, clock, repo, queue):
    adapter = FakeToolAdapter()
    adapter.add_tool(
        "search_policy",
        lambda arguments: {
            "items": [{"text": "late fee policy"}],
            "raw_marker": "RAW-OUTPUT-MUST-NOT-APPEAR",
        },
        input_schema=SEARCH_SCHEMA,
        output_schema={"type": "object"},
        risk_class="read_only",
    )
    adapter.add_tool(
        "query_sql",
        lambda arguments: {"rows": [], "sql": arguments["sql"]},
        input_schema=SQL_SCHEMA,
        output_schema={"type": "object"},
        risk_class="read_only",
    )
    app = create_app(
        settings=test_settings,
        repository=repo,
        queue=queue,
        clock=clock,
        mcp_adapter=adapter,
    )
    client = TestClient(app)
    service = RunService(repo, clock, test_settings)
    server = client.post(
        "/mcp/servers",
        json={
            "name": "history-tools",
            "transport": "stdio",
            "endpoint": "python -m history_tools",
            "version": "1.0.0",
            "env_refs": [],
        },
    )
    assert server.status_code == 201, server.text
    discovered = client.post(f"/mcp/servers/{server.json()['id']}/discover")
    assert discovered.status_code == 200, discovered.text

    def add_policy(tool_name: str, effect: str):
        response = client.post(
            "/policies",
            json={
                "scope": {"tool": tool_name, "version": "1.0.0"},
                "effect": effect,
                "conditions": {},
                "priority": 100,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    return types.SimpleNamespace(
        client=client,
        repo=repo,
        clock=clock,
        service=service,
        adapter=adapter,
        allow_rule=add_policy("search_policy", "allow"),
        approval_rule=add_policy("query_sql", "require_approval"),
    )


def _running_run(env, key: str):
    run = env.service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "history test"},
        idempotency_key=f"{key}-{uuid.uuid4().hex[:10]}",
        timeout_seconds=60,
        max_attempts=3,
    ).run
    claimed = env.service.claim(run.id, worker_id="worker-history")
    assert claimed is not None and claimed.attempt_token is not None
    return claimed


def _call(env, run, tool_name: str, arguments: dict, step: int):
    return env.client.post(
        "/tool-calls",
        json={
            "run_id": run.id,
            "attempt_token": run.attempt_token,
            "tool": {"name": tool_name, "version": "1.0.0"},
            "arguments": arguments,
            "step": step,
        },
    )


def test_history_endpoint_lists_calls_policy_latency_and_no_raw_payloads(audit_env):
    env = audit_env
    run = _running_run(env, "history")
    env.clock.advance(1)
    ok = _call(env, run, "search_policy", {"query": "late fee"}, 1)
    assert ok.status_code == 200, ok.text
    ok_body = ok.json()
    assert ok_body["outcome"] == "succeeded"

    env.clock.advance(1)
    denied = _call(env, run, "search_policy", {"query": 42}, 2)
    assert denied.status_code == 200
    denied_body = denied.json()
    assert denied_body["reason_code"] == "schema_invalid"

    response = env.client.get(f"/runs/{run.id}/tool-calls")
    assert response.status_code == 200, response.text
    assert "RAW-OUTPUT-MUST-NOT-APPEAR" not in response.text
    body = response.json()
    assert body["run_id"] == run.id
    assert body["count"] == 2
    first, second = body["items"]
    assert [first["step"], second["step"]] == [1, 2]
    assert first["id"] == ok_body["tool_call_id"]
    assert first["run_id"] == run.id
    assert first["attempt_token"] == str(run.attempt_token)
    assert first["tool_name"] == "search_policy"
    assert first["tool_version"] == "1.0.0"
    assert len(first["args_hash"]) == 64
    assert first["args_summary"] == {"keys": ["query"], "size_bytes": 20}
    assert first["status"] == "succeeded"
    assert first["policy_rule_id"] == env.allow_rule["id"]
    assert first["policy_rule_version"] == 1
    assert first["policy_effect"] == "allow"
    assert first["reason_code"] is None
    assert first["latency_ms"] == 0
    assert first["output_bytes"] > 0
    assert first["result_summary"]["status"] == "ok"
    assert first["result_summary"]["truncated"] is False
    assert first["error_code"] is None
    assert first["audit_id"] == ok_body["audit_id"]
    assert first["approval_id"] is None
    assert "output" not in first and "data" not in first

    assert second["id"] == denied_body["tool_call_id"]
    assert second["status"] == "denied"
    assert second["reason_code"] == "schema_invalid"
    assert second["policy_rule_id"] is None
    assert second["policy_rule_version"] is None
    assert second["policy_effect"] is None
    assert second["result_summary"] is None


def test_history_endpoint_empty_run_and_unknown_or_malformed_run(audit_env):
    env = audit_env
    run = _running_run(env, "empty")
    empty = env.client.get(f"/runs/{run.id}/tool-calls")
    assert empty.status_code == 200
    assert empty.json() == {"run_id": run.id, "items": [], "count": 0}

    for bad in (str(uuid.uuid4()), "not-a-uuid"):
        response = env.client.get(f"/runs/{bad}/tool-calls")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "run_not_found"


def test_audit_endpoint_filters_sorts_and_includes_approval_decision(audit_env):
    env = audit_env
    run = _running_run(env, "audit")
    other = _running_run(env, "other")

    env.clock.advance(1)
    pending = _call(env, run, "query_sql", {"sql": "SELECT 1"}, 1)
    assert pending.status_code == 202, pending.text
    approval_id = pending.json()["approval_id"]

    env.clock.advance(1)
    decided = env.client.post(
        f"/approvals/{approval_id}/decide",
        json={"decision": "approve", "actor": "alice", "reason": "safe"},
    )
    assert decided.status_code == 200, decided.text

    env.clock.advance(1)
    other_pending = _call(env, other, "query_sql", {"sql": "SELECT 2"}, 1)
    assert other_pending.status_code == 202
    other_approval = other_pending.json()["approval_id"]
    env.clock.advance(1)
    other_denied = env.client.post(
        f"/approvals/{other_approval}/decide",
        json={"decision": "deny", "actor": "bob", "reason": "no"},
    )
    assert other_denied.status_code == 200

    history = env.client.get(f"/runs/{run.id}/tool-calls").json()
    assert history["count"] == 1
    item = history["items"][0]
    assert item["status"] == "awaiting_approval"
    assert item["approval_id"] == approval_id
    assert item["policy_rule_id"] == env.approval_rule["id"]
    assert item["policy_rule_version"] == 1
    assert item["policy_effect"] == "require_approval"
    assert item["reason_code"] == "approval_required"

    response = env.client.get("/audit", params={"run_id": run.id})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 2
    assert [event["action"] for event in body["items"]] == [
        "tool.call",
        "approval.decide",
    ]
    first, second = body["items"]
    for event in body["items"]:
        assert event["run_id"] == run.id
        assert event["attempt_token"] == str(run.attempt_token)
        assert event["actor"] and event["action"]
        assert event["tool_name"] == "query_sql"
        assert event["tool_version"] == "1.0.0"
        assert event["approval_id"] == approval_id
    assert first["actor"] == "tool_gateway"
    assert first["decision"] == "require_approval"
    assert first["reason_code"] == "approval_required"
    assert first["meta"]["step"] == 1
    assert second["actor"] == "alice"
    assert second["decision"] == "approve"
    assert second["reason_code"] is None
    assert second["meta"]["status"] == "approved"

    all_audit = env.client.get("/audit")
    assert all_audit.status_code == 200
    all_body = all_audit.json()
    assert all_body["count"] == 4
    assert len({event["run_id"] for event in all_body["items"]}) == 2
    pairs = [(event["ts"], event["id"]) for event in all_body["items"]]
    assert pairs == sorted(pairs)

    for bad in (str(uuid.uuid4()), "not-a-uuid"):
        unknown = env.client.get("/audit", params={"run_id": bad})
        assert unknown.status_code == 404
        assert unknown.json()["error"]["code"] == "run_not_found"


def test_audit_and_history_redact_legacy_sensitive_values_at_read_time(audit_env):
    env = audit_env
    run = _running_run(env, "redact")
    env.clock.advance(1)
    ok = _call(env, run, "search_policy", {"query": "late fee"}, 1)
    call_id = ok.json()["tool_call_id"]
    env.repo.update_tool_call(
        call_id,
        result_summary={
            "status": "ok",
            "password": "summary-secret",
            "note": "Authorization: Bearer summary.token and bob@example.com",
            "nested": {"api_key": "summary-key", "safe": "ok"},
        },
    )
    env.clock.advance(1)
    injected = env.repo.create_audit_event(
        AuditEvent(
            id=str(uuid.uuid4()),
            ts=env.clock.now(),
            actor="carol@example.com",
            run_id=run.id,
            attempt_token=str(run.attempt_token),
            action="tool.call",
            tool_name="search_policy",
            tool_version="1.0.0",
            decision="deny",
            reason_code="tool_not_allowed",
            approval_id=None,
            latency_ms=2,
            meta={
                "password": "meta-secret",
                "contact": "dave@example.com",
                "note": "api_key=abc123 and Bearer meta.token",
                "input": {"raw": "raw-input-secret"},
                "nested": {"token": "tok-nested", "safe": "value"},
            },
        )
    )

    history = env.client.get(f"/runs/{run.id}/tool-calls")
    assert history.status_code == 200
    summary = history.json()["items"][0]["result_summary"]
    assert summary["password"] == "[REDACTED]"
    assert summary["nested"] == {"api_key": "[REDACTED]", "safe": "ok"}
    assert "summary-secret" not in history.text
    assert "summary.token" not in history.text
    assert "summary-key" not in history.text
    assert "bob@example.com" not in history.text
    assert "[REDACTED_EMAIL]" in summary["note"]

    audit = env.client.get("/audit", params={"run_id": run.id})
    assert audit.status_code == 200
    body = audit.json()
    assert body["count"] == 2
    injected_out = body["items"][1]
    assert injected_out["id"] == injected.id
    assert injected_out["actor"] == "[REDACTED_EMAIL]"
    assert injected_out["meta"]["password"] == "[REDACTED]"
    assert injected_out["meta"]["contact"] == "[REDACTED_EMAIL]"
    assert injected_out["meta"]["input"] == "[REDACTED]"
    assert injected_out["meta"]["nested"] == {"token": "[REDACTED]", "safe": "value"}
    assert "[REDACTED]" in injected_out["meta"]["note"]
    serialized = json.dumps(body)
    for secret in (
        "meta-secret",
        "dave@example.com",
        "abc123",
        "meta.token",
        "raw-input-secret",
        "tok-nested",
        "carol@example.com",
    ):
        assert secret not in serialized
