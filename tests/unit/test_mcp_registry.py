from __future__ import annotations

import pytest

from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import DomainError, InvalidRequest
from agent_platform.mcp.contracts import DiscoveredTool, McpServer
from agent_platform.mcp.registry import (
    McpRegistry,
    McpServerExists,
    McpServerNotFound,
    McpServerUnavailable,
    ToolVersionConflict,
)
from agent_platform.mcp.schema import tool_schema_hash, validate_schema_capture

QUERY_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}
OUTPUT_SCHEMA = {"type": "object", "properties": {"items": {"type": "array"}}}


class FakeAdapter:
    def __init__(self) -> None:
        self.ping_result: bool = True
        self.ping_error: Exception | None = None
        self.discover_error: Exception | None = None
        self.tools: list[DiscoveredTool] = [
            DiscoveredTool(
                name="search_policy",
                input_schema=QUERY_SCHEMA,
                output_schema=OUTPUT_SCHEMA,
                risk_class="read_only",
            ),
            DiscoveredTool(
                name="query_sql",
                input_schema={"type": "object", "properties": {"sql": {"type": "string"}}},
                output_schema={"type": "object"},
                risk_class="read_only",
            ),
        ]
        self.pings: list[str] = []
        self.discovers: list[str] = []

    def ping(self, server: McpServer) -> bool:
        self.pings.append(server.id)
        if self.ping_error is not None:
            raise self.ping_error
        return self.ping_result

    def discover_tools(self, server: McpServer) -> list[DiscoveredTool]:
        self.discovers.append(server.id)
        if self.discover_error is not None:
            raise self.discover_error
        return list(self.tools)


def make_registry():
    repo = InMemoryRepository()
    clock = FakeClock()
    adapter = FakeAdapter()
    return McpRegistry(repo, adapter=adapter, clock=clock), repo, clock, adapter


def register(registry: McpRegistry, **overrides):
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


def test_register_server_validates_and_rejects_duplicate_name():
    registry, repo, clock, _ = make_registry()
    server = register(registry)
    assert server.name == "policy-tools"
    assert server.health == "unknown"
    assert server.health_checked_at is None
    assert server.env_refs == ["POLICY_DB_URL"]
    assert server.created_at == clock.now()
    assert repo.get_mcp_server(server.id) == server
    assert repo.find_mcp_server_by_name("policy-tools") == server

    with pytest.raises(McpServerExists) as exc:
        register(registry)
    assert exc.value.code == "mcp_server_exists"
    assert exc.value.http_status == 409

    for bad in (
        {"transport": "http"},
        {"endpoint": ""},
        {"name": " "},
        {"version": ""},
        {"env_refs": ["not-a-name"]},
        {"env_refs": [""]},
    ):
        with pytest.raises((InvalidRequest, DomainError)):
            register(registry, name=bad.get("name", "other"), **{
                k: v for k, v in bad.items() if k != "name"
            })

    second = register(registry, name="alpha-tools")
    assert [item.name for item in registry.list_servers()] == ["alpha-tools", "policy-tools"]
    assert repo.get_mcp_server(second.id) == second


def test_schema_capture_validation_and_canonical_hash():
    assert validate_schema_capture(QUERY_SCHEMA, label="input_schema") == QUERY_SCHEMA
    h1 = tool_schema_hash(QUERY_SCHEMA, OUTPUT_SCHEMA)
    h2 = tool_schema_hash(
        {
            "required": ["query"],
            "properties": {"query": {"type": "string"}},
            "type": "object",
        },
        OUTPUT_SCHEMA,
    )
    assert h1 == h2
    assert len(h1) == 64 and int(h1, 16) >= 0
    assert h1 != tool_schema_hash(QUERY_SCHEMA, {"type": "object"})
    assert h1 != tool_schema_hash({**QUERY_SCHEMA, "additionalProperties": False}, OUTPUT_SCHEMA)

    for bad in (
        "not-an-object",
        None,
        [],
        {"type": "nonsense"},
        {"type": "object", "properties": []},
        {"type": "object", "properties": {"q": "string"}},
        {"type": "object", "required": "q"},
        {"type": "object", "required": [1]},
        {"type": "object", "items": "not-an-object"},
    ):
        with pytest.raises(InvalidRequest):
            validate_schema_capture(bad, label="input_schema")


def test_discover_captures_schemas_hashes_and_is_idempotent():
    registry, repo, clock, adapter = make_registry()
    server = register(registry)

    tools = registry.discover_server(server.id)
    assert [tool.name for tool in tools] == ["search_policy", "query_sql"]
    assert all(tool.server_id == server.id for tool in tools)
    assert all(tool.version == server.version for tool in tools)
    assert tools[0].risk_class == "read_only"
    assert tools[0].schema_hash == tool_schema_hash(QUERY_SCHEMA, OUTPUT_SCHEMA)
    assert tools[0].input_schema == QUERY_SCHEMA
    assert tools[0].output_schema == OUTPUT_SCHEMA

    updated = repo.get_mcp_server(server.id)
    assert updated.health == "connected"
    assert updated.health_checked_at == clock.now()
    assert len(repo.list_tool_definitions(server_id=server.id)) == 2
    assert [t.name for t in repo.list_tool_definitions(name="query_sql")] == ["query_sql"]

    # Re-discovery of identical schemas is idempotent (same ids, no duplicate rows).
    again = registry.discover_server(server.id)
    assert [tool.id for tool in again] == [tool.id for tool in tools]
    assert len(repo.list_tool_definitions(server_id=server.id)) == 2
    assert adapter.discovers == [server.id, server.id]

    listed = registry.list_tools(server="policy-tools")
    assert [tool.name for tool in listed] == ["query_sql", "search_policy"]
    assert [tool.id for tool in registry.list_tools(server=server.id, name="query_sql")] == [
        tools[1].id
    ]
    assert registry.list_tools(name="missing") == []
    assert registry.list_tools(server="missing-server") == []


def test_discover_rejects_malformed_schema_and_duplicate_version_conflict_without_partial_rows():
    registry, repo, clock, adapter = make_registry()
    server = register(registry)

    adapter.tools = [
        DiscoveredTool(name="good", input_schema=QUERY_SCHEMA, output_schema={}),
        DiscoveredTool(name="bad", input_schema={"type": "nope"}, output_schema={}),
    ]
    with pytest.raises(InvalidRequest):
        registry.discover_server(server.id)
    assert repo.list_tool_definitions(server_id=server.id) == []
    assert repo.get_mcp_server(server.id).health_checked_at is None

    adapter.tools = [
        DiscoveredTool(name="search_policy", input_schema=QUERY_SCHEMA, output_schema=OUTPUT_SCHEMA)
    ]
    first = registry.discover_server(server.id)
    assert len(first) == 1
    adapter.tools = [
        DiscoveredTool(
            name="search_policy",
            input_schema={**QUERY_SCHEMA, "additionalProperties": False},
            output_schema=OUTPUT_SCHEMA,
        ),
        DiscoveredTool(name="new_tool", input_schema=QUERY_SCHEMA, output_schema={}),
    ]
    with pytest.raises(ToolVersionConflict) as exc:
        registry.discover_server(server.id)
    assert exc.value.code == "tool_version_conflict"
    assert exc.value.http_status == 409
    # No partial rows from the conflicting discovery batch.
    assert [tool.name for tool in repo.list_tool_definitions(server_id=server.id)] == [
        "search_policy"
    ]


def test_ping_and_discover_failure_update_health_and_map_errors():
    registry, repo, clock, adapter = make_registry()
    server = register(registry)
    assert adapter.pings == []

    connected = registry.ping_server(server.id)
    assert connected.health == "connected"
    assert connected.health_checked_at == clock.now()
    assert adapter.pings == [server.id]

    adapter.ping_result = False
    unhealthy = registry.ping_server(server.id)
    assert unhealthy.health == "unhealthy"

    adapter.ping_error = RuntimeError("connection refused")
    raised = registry.ping_server(server.id)
    assert raised.health == "unhealthy"
    assert repo.get_mcp_server(server.id).health == "unhealthy"

    adapter.discover_error = RuntimeError("server crashed")
    with pytest.raises(McpServerUnavailable) as exc:
        registry.discover_server(server.id)
    assert exc.value.code == "server_unavailable"
    assert exc.value.http_status == 502
    assert repo.get_mcp_server(server.id).health == "unhealthy"

    with pytest.raises(McpServerNotFound) as missing:
        registry.ping_server("00000000-0000-0000-0000-000000000000")
    assert missing.value.code == "mcp_server_not_found"
    assert missing.value.http_status == 404
    with pytest.raises(McpServerNotFound):
        registry.discover_server("00000000-0000-0000-0000-000000000000")
