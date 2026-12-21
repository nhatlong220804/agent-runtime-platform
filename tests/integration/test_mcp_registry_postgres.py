"""Integration tests for M4-T03 registry persistence on PostgreSQL 16."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import InvalidRequest
from agent_platform.mcp.contracts import DiscoveredTool
from agent_platform.mcp.registry import (
    McpRegistry,
    McpServerExists,
    McpServerUnavailable,
    ToolVersionConflict,
)

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
QUERY_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}


class FakeAdapter:
    def __init__(self) -> None:
        self.ping_ok = True
        self.discover_error: Exception | None = None
        self.tools = [
            DiscoveredTool(
                name="search_policy",
                input_schema=QUERY_SCHEMA,
                output_schema={"type": "object"},
                risk_class="read_only",
            ),
            DiscoveredTool(
                name="query_sql",
                input_schema={"type": "object"},
                output_schema={"type": "object"},
                risk_class="read_only",
            ),
        ]

    def ping(self, server) -> bool:
        return self.ping_ok

    def discover_tools(self, server):
        if self.discover_error is not None:
            raise self.discover_error
        return list(self.tools)


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


@pytest.fixture
def ctx():
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE policy_rules, tool_definitions, mcp_servers "
                "RESTART IDENTITY CASCADE"
            )
        )
    repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
    adapter = FakeAdapter()
    clock = FakeClock()
    yield {
        "engine": engine,
        "repo": repo,
        "adapter": adapter,
        "clock": clock,
        "registry": McpRegistry(repo, adapter=adapter, clock=clock),
    }
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE policy_rules, tool_definitions, mcp_servers "
                "RESTART IDENTITY CASCADE"
            )
        )
    engine.dispose()


def _register(registry: McpRegistry, **overrides):
    payload = {
        "name": "policy-tools",
        "transport": "stdio",
        "endpoint": "python -m policy_tools",
        "version": "1.0.0",
        "env_refs": ["POLICY_DB_URL"],
        "description": "fixture",
    }
    payload.update(overrides)
    return registry.register_server(**payload)


def test_mcp_registry_persists_servers_tools_and_health_on_postgres(ctx):
    registry = ctx["registry"]
    repo = ctx["repo"]
    adapter = ctx["adapter"]
    clock = ctx["clock"]

    server = _register(registry)
    assert repo.get_mcp_server(server.id) == server
    assert repo.find_mcp_server_by_name("policy-tools") == server
    with pytest.raises(McpServerExists):
        _register(registry)
    second = _register(registry, name="alpha-tools", version="2.0.0")
    assert [s.name for s in registry.list_servers()] == ["alpha-tools", "policy-tools"]

    tools = registry.discover_server(server.id)
    assert [t.name for t in tools] == ["search_policy", "query_sql"]
    assert all(len(t.schema_hash) == 64 for t in tools)
    assert [t.name for t in repo.list_tool_definitions(server_id=server.id)] == [
        "query_sql",
        "search_policy",
    ]
    assert [t.name for t in registry.list_tools(server="policy-tools")] == [
        "query_sql",
        "search_policy",
    ]
    assert [t.id for t in registry.list_tools(server=server.id, name="query_sql")] == [
        tools[1].id
    ]
    stored = repo.get_mcp_server(server.id)
    assert stored.health == "connected"
    assert stored.health_checked_at == clock.now()

    again = registry.discover_server(server.id)
    assert [t.id for t in again] == [t.id for t in tools]

    adapter.tools = [
        DiscoveredTool(
            name="search_policy",
            input_schema={**QUERY_SCHEMA, "additionalProperties": False},
            output_schema={"type": "object"},
        )
    ]
    with pytest.raises(ToolVersionConflict) as conflict:
        registry.discover_server(server.id)
    assert conflict.value.http_status == 409
    assert len(repo.list_tool_definitions(server_id=server.id)) == 2

    adapter.tools = [
        DiscoveredTool(name="bad", input_schema={"type": "not-valid"}, output_schema={})
    ]
    with pytest.raises(InvalidRequest):
        registry.discover_server(server.id)
    assert len(repo.list_tool_definitions(server_id=server.id)) == 2

    adapter.ping_ok = False
    assert registry.ping_server(server.id).health == "unhealthy"
    adapter.discover_error = RuntimeError("connection refused")
    with pytest.raises(McpServerUnavailable) as unavailable:
        registry.discover_server(server.id)
    assert unavailable.value.code == "server_unavailable"
    assert repo.get_mcp_server(server.id).health == "unhealthy"
    assert repo.get_mcp_server(second.id).health == "unknown"
