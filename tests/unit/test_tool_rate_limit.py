"""M4-T15 unit tests for per-run/per-tool rate limiting and settings."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.gateway import ToolGateway
from agent_platform.mcp.registry import McpRegistry
from agent_platform.policy.contracts import PolicyRule
from agent_platform.service.runs import RunService

QUERY_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}
SQL_SCHEMA = {
    "type": "object",
    "properties": {"sql": {"type": "string"}},
    "required": ["sql"],
}


def _env(*, max_calls: int = 2):
    clock = FakeClock()
    repo = InMemoryRepository()
    adapter = FakeToolAdapter()
    adapter.add_tool(
        "search_policy",
        lambda arguments: {"query": arguments["query"]},
        input_schema=QUERY_SCHEMA,
        output_schema={"type": "object"},
        risk_class="read_only",
    )
    adapter.add_tool(
        "query_sql",
        lambda arguments: {"sql": arguments["sql"]},
        input_schema=SQL_SCHEMA,
        output_schema={"type": "object"},
        risk_class="read_only",
    )
    registry = McpRegistry(repo, adapter=adapter, clock=clock)
    server = registry.register_server(
        name="rate-tools",
        transport="stdio",
        endpoint="python -m rate_tools",
        version="1.0.0",
    )
    registry.discover_server(server.id)
    for tool_name in ("search_policy", "query_sql"):
        repo.create_policy_rule(
            PolicyRule(
                id=str(uuid.uuid4()),
                rule_version=1,
                tool_name=tool_name,
                tool_version="1.0.0",
                effect="allow",
                conditions={},
                priority=100,
                enabled=True,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                created_by="admin",
            )
        )
    service = RunService(repo, clock, Settings())
    run = service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "rate limit"},
        idempotency_key=f"rate-{uuid.uuid4().hex[:10]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run
    claimed = service.claim(run.id, worker_id="worker-rate")
    assert claimed is not None and claimed.attempt_token is not None
    gateway = ToolGateway(
        repo,
        adapter,
        clock,
        run_service=service,
        max_calls_per_tool_per_run=max_calls,
    )
    return repo, adapter, gateway, claimed


def _call(gateway, run, tool_name: str, arguments: dict, step: int):
    return gateway.handle_tool_call(
        run_id=run.id,
        attempt_token=str(run.attempt_token),
        tool_name=tool_name,
        tool_version="1.0.0",
        arguments=arguments,
        step=step,
    )


def test_rate_limit_is_per_tool_per_run_and_denied_calls_do_not_consume():
    repo, adapter, gateway, run = _env(max_calls=2)

    for step in (1, 2):
        body = _call(
            gateway, run, "search_policy", {"query": "late fee"}, step
        ).body
        assert body["outcome"] == "succeeded"
    denied = _call(gateway, run, "search_policy", {"query": "late fee"}, 3)
    assert denied.status_code == 200
    assert denied.body["outcome"] == "denied"
    assert denied.body["reason_code"] == "rate_limited"
    assert [call["tool_name"] for call in adapter.calls].count("search_policy") == 2

    # A different tool in the same run has its own budget.
    for step in (4, 5):
        body = _call(gateway, run, "query_sql", {"sql": "SELECT 1"}, step).body
        assert body["outcome"] == "succeeded"
    denied_other = _call(gateway, run, "query_sql", {"sql": "SELECT 1"}, 6)
    assert denied_other.body["reason_code"] == "rate_limited"
    assert len(adapter.calls) == 4

    calls = repo.list_tool_calls(run_id=run.id)
    assert [call.status for call in calls[2:3]] == ["budget_exceeded"]
    assert calls[2].reason_code == "rate_limited"
    assert calls[2].policy_rule_id == calls[0].policy_rule_id
    audits = repo.list_audit_events(run_id=run.id)
    rate_audits = [audit for audit in audits if audit.reason_code == "rate_limited"]
    assert len(rate_audits) == 2
    assert all(audit.decision == "deny" for audit in rate_audits)
    assert all(audit.meta["rule_version"] == 1 for audit in rate_audits)

    # A new run gets a fresh per-run budget.
    new_run = gateway.run_service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "fresh"},
        idempotency_key=f"rate-fresh-{uuid.uuid4().hex[:10]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run
    claimed = gateway.run_service.claim(new_run.id, worker_id="worker-rate")
    assert claimed is not None and claimed.attempt_token is not None
    fresh = _call(
        gateway, claimed, "search_policy", {"query": "late fee"}, 1
    ).body
    assert fresh["outcome"] == "succeeded"


def test_gateway_validates_rate_limit_and_settings_env(monkeypatch):
    repo = InMemoryRepository()
    adapter = FakeToolAdapter()
    for bad in (0, -1, True, 1.5, "3"):
        with pytest.raises(ValueError):
            ToolGateway(repo, adapter, max_calls_per_tool_per_run=bad)

    for name in ("TOOL_MAX_CALLS_PER_RUN",):
        monkeypatch.delenv(name, raising=False)
    assert Settings.from_env().tool_max_calls_per_run == 20
    monkeypatch.setenv("TOOL_MAX_CALLS_PER_RUN", "7")
    assert Settings.from_env().tool_max_calls_per_run == 7
    assert os.environ["TOOL_MAX_CALLS_PER_RUN"] == "7"
