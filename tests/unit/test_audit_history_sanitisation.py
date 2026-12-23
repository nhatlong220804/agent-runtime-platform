"""M4-T14 unit tests for read-time audit/history sanitisation helpers."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from agent_platform.api.audit import (
    to_audit_event_out,
    to_tool_call_history_out,
)
from agent_platform.mcp.contracts import AuditEvent, ToolCall
from agent_platform.policy.contracts import PolicyRule

NOW = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)


def _call(**overrides) -> ToolCall:
    data = {
        "id": "00000000-0000-0000-0000-000000000001",
        "run_id": "00000000-0000-0000-0000-000000000010",
        "attempt_token": "00000000-0000-0000-0000-000000000020",
        "step": 1,
        "tool_name": "search_policy",
        "tool_version": "1.0.0",
        "args_hash": "a" * 64,
        "args_summary": {
            "keys": ["query"],
            "size_bytes": 12,
            "password": "arg-secret",
            "nested": {"api_key": "key-secret", "safe": "ok"},
        },
        "status": "succeeded",
        "policy_rule_id": "00000000-0000-0000-0000-000000000030",
        "reason_code": None,
        "started_at": NOW,
        "finished_at": NOW,
        "latency_ms": 4,
        "output_bytes": 42,
        "result_summary": {
            "status": "ok",
            "output_count": 1,
            "note": "Bearer result-token and alice@example.com",
            "token": "tok-123",
        },
        "error_code": None,
        "audit_id": "00000000-0000-0000-0000-000000000040",
        "approval_id": None,
    }
    data.update(overrides)
    return ToolCall(**data)


def _rule() -> PolicyRule:
    return PolicyRule(
        id="00000000-0000-0000-0000-000000000030",
        rule_version=3,
        tool_name="search_policy",
        tool_version="1.0.0",
        effect="allow",
        conditions={},
        priority=100,
        enabled=True,
        created_at=NOW,
        created_by="admin",
    )


def test_tool_call_history_out_sanitises_args_and_result_summaries():
    out = to_tool_call_history_out(_call(), _rule())
    assert out.step == 1
    assert out.policy_rule_id == "00000000-0000-0000-0000-000000000030"
    assert out.policy_rule_version == 3
    assert out.policy_effect == "allow"
    assert out.latency_ms == 4
    assert out.args_summary["keys"] == ["query"]
    assert out.args_summary["password"] == "[REDACTED]"
    assert out.args_summary["nested"] == {"api_key": "[REDACTED]", "safe": "ok"}
    assert out.result_summary["token"] == "[REDACTED]"
    assert out.result_summary["status"] == "ok"
    result_note = out.result_summary["note"]
    assert "result-token" not in result_note
    assert "alice@example.com" not in result_note
    assert "[REDACTED]" in result_note and "[REDACTED_EMAIL]" in result_note
    serialized = json.dumps(out.model_dump(mode="json"), ensure_ascii=False)
    for secret in (
        "arg-secret",
        "key-secret",
        "result-token",
        "tok-123",
        "alice@example.com",
    ):
        assert secret not in serialized


def test_tool_call_history_out_handles_missing_rule_and_empty_summaries():
    out = to_tool_call_history_out(
        _call(
            policy_rule_id=None,
            args_summary={},
            result_summary=None,
            status="denied",
            latency_ms=None,
        ),
        None,
    )
    assert out.policy_rule_id is None
    assert out.policy_rule_version is None
    assert out.policy_effect is None
    assert out.args_summary == {}
    assert out.result_summary is None


def test_audit_event_out_sanitises_actor_and_nested_meta():
    event = AuditEvent(
        id="00000000-0000-0000-0000-000000000050",
        ts=NOW,
        actor="operator@example.com",
        run_id="00000000-0000-0000-0000-000000000010",
        attempt_token="00000000-0000-0000-0000-000000000020",
        action="tool.call",
        tool_name="query_sql",
        tool_version="1.0.0",
        decision="deny",
        reason_code="query_rejected",
        approval_id=None,
        latency_ms=7,
        meta={
            "step": 2,
            "password": "meta-secret",
            "details": {
                "authorization": "Bearer super.secret",
                "contact": "bob@example.com",
                "safe": "value",
            },
            "items": [{"token": "tok-nested"}, "Bearer list.secret"],
        },
    )
    out = to_audit_event_out(event)
    assert out.actor == "[REDACTED_EMAIL]"
    assert out.tool_name == "query_sql"
    assert out.decision == "deny"
    assert out.reason_code == "query_rejected"
    assert out.meta["step"] == 2
    assert out.meta["password"] == "[REDACTED]"
    assert out.meta["details"]["authorization"] == "[REDACTED]"
    assert out.meta["details"]["contact"] == "[REDACTED_EMAIL]"
    assert out.meta["details"]["safe"] == "value"
    assert out.meta["items"][0]["token"] == "[REDACTED]"
    assert "list.secret" not in str(out.meta["items"][1])
    serialized = json.dumps(out.model_dump(mode="json"), ensure_ascii=False)
    for secret in (
        "operator@example.com",
        "meta-secret",
        "super.secret",
        "bob@example.com",
        "tok-nested",
        "list.secret",
    ):
        assert secret not in serialized
