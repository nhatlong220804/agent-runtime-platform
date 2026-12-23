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


@pytest.fixture
def audit_env(test_settings, clock, repo, queue):
    adapter = FakeToolAdapter()
    adapter.add_tool(
        "search_policy",
        lambda arguments: {
            "items": [{"text": "late fee policy"}],
            "raw_marker": "RAW-PAYLOAD-NOT-IN-HISTORY",
        },
        input_schema=QUERY_SCHEMA,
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
            "name": "audit-tools",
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

    def policy(tool_name, effect):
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
        app=app,
        client=client,
        repo=repo,
        queue=queue,
        clock=clock,
        service=service,
        adapter=adapter,
        server_id=server_id,
        allow_rule=policy("search_policy", "allow"),
        approval_rule=policy("query_sql", "require_approval"),
    )


def _new_running_run(env, key="audit"):
    run = env.service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "audit test"},
        idempotency_key=f"{key}-{uuid.uuid4().hex[:10]}",
        timeout_seconds=60,
        max_attempts=3,
    ).run
    claimed = env.service.claim(run.id, worker_id="worker-test")
    assert claimed is not None and claimed.attempt_token is not None
    return claimed


def _call(env, run, tool_name, arguments, *, step=1):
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


def test_tool_call_history_lists_status_policy_latency_summary_and_404(audit_env):
    env = audit_env
    run = _new_running_run(env)

    env.clock.advance(1)
    success = _call(env, run, "search_policy", {"query": "late fee"}, step=1)
    assert success.status_code == 200, success.text
    success_body = success.json()
    assert success_body["outcome"] == "succeeded"
    assert len(env.adapter.calls) == 1

    env.clock.advance(1)
    denied = _call(env, run, "search_policy", {"query": 123}, step=2)
    assert denied.status_code == 200
    denied_body = denied.json()
    assert denied_body["outcome"] == "denied"
    assert denied_body["reason_code"] == "schema_invalid"
    assert len(env.adapter.calls) == 1

    response = env.client.get(f"/runs/{run.id}/tool-calls")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["run_id"] == run.id
    assert body["count"] == 2 == len(body["items"])
    assert [item["step"] for item in body["items"]] == [1, 2]

    first = body["items"][0]
    assert first["id"] == success_body["tool_call_id"]
    assert first["run_id"] == run.id
    assert first["attempt_token"] == str(run.attempt_token)
    assert first["tool_name"] == "search_policy"
    assert first["tool_version"] == "1.0.0"
    assert first["args_hash"] and len(first["args_hash"]) == 64
    assert first["args_summary"]["keys"] == ["query"]
    assert first["status"] == "succeeded"
    assert first["policy_rule_id"] == env.allow_rule["id"]
    assert first["policy_rule_version"] == 1
    assert first["policy_effect"] == "allow"
    assert first["reason_code"] is None
    assert isinstance(first["latency_ms"], int) and first["latency_ms"] >= 0
    assert first["output_bytes"] > 0
    assert first["result_summary"]["status"] == "ok"
    assert first["result_summary"]["error_code"] is None
    assert first["error_code"] is None
    assert first["audit_id"] == success_body["audit_id"]
    assert first["approval_id"] is None
    assert "output" not in first and "data" not in first

    second = body["items"][1]
    assert second["id"] == denied_body["tool_call_id"]
    assert second["step"] == 2
    assert second["status"] == "denied"
    assert second["reason_code"] == "schema_invalid"
    assert second["policy_rule_id"] is None
    assert second["policy_rule_version"] is None
    assert second["policy_effect"] is None
    assert second["latency_ms"] is None
    assert second["result_summary"] is None

    assert "RAW-PAYLOAD-NOT-IN-HISTORY" not in response.text

    empty_run = _new_running_run(env, key="empty")
    empty = env.client.get(f"/runs/{empty_run.id}/tool-calls")
    assert empty.status_code == 200
    assert empty.json() == {"run_id": empty_run.id, "items": [], "count": 0}

    unknown = env.client.get(f"/runs/{uuid.uuid4()}/tool-calls")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "run_not_found"
    malformed = env.client.get("/runs/not-a-uuid/tool-calls")
    assert malformed.status_code == 404
    assert malformed.json()["error"]["code"] == "run_not_found"


def test_audit_query_shows_required_fields_and_redacts_sensitive_meta(audit_env):
    env = audit_env
    run = _new_running_run(env, key="audit-fields")
    other = _new_running_run(env, key="other")

    env.clock.advance(1)
    pending = _call(
        env, run, "query_sql", {"sql": "SELECT 1"}, step=1
    )
    assert pending.status_code == 202, pending.text
    pending_body = pending.json()
    approval_id = pending_body["approval_id"]

    env.clock.advance(1)
    decided = env.client.post(
        f"/approvals/{approval_id}/decide",
        json={"decision": "approve", "actor": "alice", "reason": "looks safe"},
    )
    assert decided.status_code == 200, decided.text

    # History shows the approval binding and policy rule for the awaiting call.
    history = env.client.get(f"/runs/{run.id}/tool-calls").json()
    assert history["count"] == 1
    item = history["items"][0]
    assert item["status"] == "awaiting_approval"
    assert item["approval_id"] == approval_id
    assert item["policy_rule_id"] == env.approval_rule["id"]
    assert item["policy_rule_version"] == 1
    assert item["policy_effect"] == "require_approval"
    assert item["reason_code"] == "approval_required"

    # A legacy/defensive audit row with secrets and raw-looking meta must be sanitised.
    env.clock.advance(1)
    injected = env.repo.create_audit_event(
        AuditEvent(
            id=str(uuid.uuid4()),
            ts=env.clock.now(),
            actor="alice@example.com",
            run_id=run.id,
            attempt_token=str(run.attempt_token),
            action="tool.call",
            tool_name="search_policy",
            tool_version="1.0.0",
            decision="deny",
            reason_code="tool_not_allowed",
            approval_id=None,
            latency_ms=3,
            meta={
                "password": "hunter2",
                "note": "Authorization: Bearer super.secret and api_key=abc123",
                "contact": "bob@example.com",
                "input": {"raw": "secret raw input"},
                "nested": {"token": "tok-123", "safe": "ok"},
                "step": 9,
            },
        )
    )
    env.clock.advance(1)
    other_event = env.repo.create_audit_event(
        AuditEvent(
            id=str(uuid.uuid4()),
            ts=env.clock.now(),
            actor="tool_gateway",
            run_id=other.id,
            attempt_token=str(other.attempt_token),
            action="tool.call",
            tool_name="search_policy",
            tool_version="1.0.0",
            decision="allow",
            reason_code=None,
            approval_id=None,
            latency_ms=1,
            meta={"step": 1},
        )
    )

    response = env.client.get("/audit", params={"run_id": run.id})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 3 == len(body["items"])
    actions = [event["action"] for event in body["items"]]
    assert actions == ["tool.call", "approval.decide", "tool.call"]
    tool_event, decision_event, injected_event = body["items"]

    for event in body["items"]:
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
        } <= set(event)
        assert event["run_id"] == run.id
        assert event["attempt_token"] == str(run.attempt_token)

    assert tool_event["actor"] == "tool_gateway"
    assert tool_event["action"] == "tool.call"
    assert tool_event["tool_name"] == "query_sql"
    assert tool_event["tool_version"] == "1.0.0"
    assert tool_event["decision"] == "require_approval"
    assert tool_event["reason_code"] == "approval_required"
    assert tool_event["approval_id"] == approval_id
    assert tool_event["meta"]["step"] == 1

    assert decision_event["actor"] == "alice"
    assert decision_event["action"] == "approval.decide"
    assert decision_event["tool_name"] == "query_sql"
    assert decision_event["tool_version"] == "1.0.0"
    assert decision_event["decision"] == "approve"
    assert decision_event["reason_code"] is None
    assert decision_event["approval_id"] == approval_id

    assert injected_event["id"] == injected.id
    assert injected_event["actor"] == "[REDACTED_EMAIL]"
    assert injected_event["decision"] == "deny"
    assert injected_event["reason_code"] == "tool_not_allowed"
    assert injected_event["meta"]["password"] == "[REDACTED]"
    assert injected_event["meta"]["contact"] == "[REDACTED_EMAIL]"
    assert injected_event["meta"]["input"] == "[REDACTED]"
    assert injected_event["meta"]["nested"]["token"] == "[REDACTED]"
    assert injected_event["meta"]["nested"]["safe"] == "ok"
    assert injected_event["meta"]["step"] == 9
    serialized = json.dumps(body)
    for secret in (
        "hunter2",
        "super.secret",
        "abc123",
        "bob@example.com",
        "secret raw input",
        "tok-123",
        "alice@example.com",
    ):
        assert secret not in serialized

    all_audit = env.client.get("/audit")
    assert all_audit.status_code == 200
    all_body = all_audit.json()
    assert all_body["count"] == 4
    pairs = [(event["ts"], event["id"]) for event in all_body["items"]]
    assert pairs == sorted(pairs)
    assert other_event.id in [event["id"] for event in all_body["items"]]

    unknown = env.client.get("/audit", params={"run_id": str(uuid.uuid4())})
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "run_not_found"
    bad = env.client.get("/audit", params={"run_id": "not-a-uuid"})
    assert bad.status_code == 404
    assert bad.json()["error"]["code"] == "run_not_found"


def test_tool_call_history_sanitises_summary_fields(audit_env):
    env = audit_env
    run = _new_running_run(env, key="summary")
    env.clock.advance(1)
    response = _call(env, run, "search_policy", {"query": "late fee"}, step=1)
    call_id = response.json()["tool_call_id"]
    env.repo.update_tool_call(
        call_id,
        result_summary={
            "status": "ok",
            "password": "hunter2",
            "note": "Bearer secret-token-value and bob@example.com",
            "nested": {"api_key": "key-123", "safe": "value"},
        },
    )
    history = env.client.get(f"/runs/{run.id}/tool-calls")
    assert history.status_code == 200
    summary = history.json()["items"][0]["result_summary"]
    assert summary["status"] == "ok"
    assert summary["password"] == "[REDACTED]"
    assert summary["nested"]["api_key"] == "[REDACTED]"
    assert summary["nested"]["safe"] == "value"
    assert "secret-token-value" not in history.text
    assert "hunter2" not in history.text
    assert "bob@example.com" not in history.text
    assert "[REDACTED]" in summary["note"]
    assert "[REDACTED_EMAIL]" in summary["note"]
