"""M4-T13 gateway timeout enforcement test (bounded per-tool invocation)."""

from __future__ import annotations

import time
import uuid

import pytest

from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.mcp.contracts import DiscoveredTool
from agent_platform.mcp.gateway import ToolGateway
from agent_platform.mcp.registry import McpRegistry
from agent_platform.policy.contracts import PolicyRule
from agent_platform.service.runs import RunService


class _SlowAdapter:
    def __init__(self, *, sleep_seconds: float) -> None:
        self.sleep_seconds = sleep_seconds
        self.calls = 0

    def ping(self, server) -> bool:
        return True

    def discover_tools(self, server):
        return [
            DiscoveredTool(
                name="slow_tool",
                input_schema={"type": "object", "additionalProperties": True},
                output_schema={"type": "object"},
                risk_class="read_only",
            )
        ]

    def call_tool(self, server, tool_name, arguments):
        self.calls += 1
        time.sleep(self.sleep_seconds)
        return {"late": True}


def test_gateway_enforces_per_tool_timeout_and_records_timeout(test_settings):
    repo = InMemoryRepository()
    clock = FakeClock()
    adapter = _SlowAdapter(sleep_seconds=0.25)
    registry = McpRegistry(repo, adapter=adapter, clock=clock)
    server = registry.register_server(
        name="slow-server",
        transport="stdio",
        endpoint="in-process://slow",
        version="1.0.0",
    )
    registry.discover_server(server.id)
    repo.create_policy_rule(
        PolicyRule(
            id=str(uuid.uuid4()),
            rule_version=1,
            tool_name="slow_tool",
            tool_version="1.0.0",
            effect="allow",
            conditions={},
            priority=100,
            enabled=True,
            created_at=clock.now(),
            created_by="admin",
        )
    )
    service = RunService(repo, clock, test_settings)
    run = service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "slow"},
        idempotency_key=f"slow-{uuid.uuid4().hex[:8]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run
    claimed = service.claim(run.id, worker_id="worker-test")
    assert claimed is not None and claimed.attempt_token is not None

    gateway = ToolGateway(
        repo,
        adapter=adapter,
        clock=clock,
        default_timeout_seconds=5.0,
        tool_timeouts={"slow_tool": 0.05},
    )
    started = time.monotonic()
    result = gateway.handle_tool_call(
        run_id=run.id,
        attempt_token=str(claimed.attempt_token),
        tool_name="slow_tool",
        tool_version="1.0.0",
        arguments={},
        step=1,
    )
    elapsed = time.monotonic() - started
    assert result.status_code == 200
    assert result.body["outcome"] == "failed"
    assert result.body["reason_code"] == "timeout"
    assert result.body["output"]["status"] == "error"
    assert result.body["output"]["error_code"] == "timeout"
    assert elapsed < 0.2
    audits = repo.list_audit_events(run_id=run.id)
    assert len(audits) == 1
    assert audits[0].decision == "error"
    assert audits[0].reason_code == "timeout"

    with pytest.raises(ValueError):
        ToolGateway(repo, adapter=adapter, clock=clock, default_timeout_seconds=0)
    with pytest.raises(ValueError):
        ToolGateway(repo, adapter=adapter, clock=clock, tool_timeouts={"x": 121})
