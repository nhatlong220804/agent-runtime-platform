from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.mcp.adapters.base import AdapterCallResult, ToolAdapter
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.adapters.stdio import StdioMcpAdapter, build_stdio_parameters
from agent_platform.mcp.contracts import McpServer
from agent_platform.mcp.registry import McpRegistry

QUERY_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}
OUTPUT_SCHEMA = {"type": "object"}


def make_server(
    *,
    transport: str = "stdio",
    endpoint: str = "python -m policy_tools",
    env_refs: list[str] | None = None,
) -> McpServer:
    return McpServer(
        id="00000000-0000-0000-0000-000000000001",
        name="policy-tools",
        transport=transport,
        endpoint=endpoint,
        version="1.0.0",
        env_refs=list(env_refs or []),
        description=None,
        health="unknown",
        health_checked_at=None,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_fake_adapter_ping_discover_and_call_are_deterministic():
    adapter = FakeToolAdapter()
    tool = adapter.add_tool(
        "search_policy",
        lambda arguments: {"query": arguments["query"], "items": [1, 2]},
        input_schema=QUERY_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
        risk_class="read_only",
    )
    adapter.add_tool("static_tool", {"fixed": True})
    adapter.add_tool(
        "errored",
        lambda arguments: AdapterCallResult(
            data=None, is_error=True, error_code="tool_error"
        ),
    )
    server = make_server()
    assert isinstance(adapter, ToolAdapter)

    assert adapter.ping(server) is True
    assert adapter.ping_calls == [server.id]
    tools = adapter.discover_tools(server)
    assert [item.name for item in tools] == ["search_policy", "static_tool", "errored"]
    assert tools[0] == tool and tools[0].risk_class == "read_only"
    assert adapter.discover_calls == [server.id]

    result = adapter.call_tool(server, "search_policy", {"query": "late fee"})
    assert result == AdapterCallResult(
        data={"query": "late fee", "items": [1, 2]}, is_error=False, error_code=None
    )
    assert adapter.calls == [
        {
            "server_id": server.id,
            "tool_name": "search_policy",
            "arguments": {"query": "late fee"},
        }
    ]
    assert adapter.call_tool(server, "static_tool", {}) == AdapterCallResult(
        data={"fixed": True}
    )
    errored = adapter.call_tool(server, "errored", {})
    assert errored.is_error is True and errored.error_code == "tool_error"

    adapter.ping_ok = False
    assert adapter.ping(server) is False
    adapter.ping_error = RuntimeError("ping crashed")
    with pytest.raises(RuntimeError):
        adapter.ping(server)
    adapter.discover_error = RuntimeError("discover crashed")
    with pytest.raises(RuntimeError):
        adapter.discover_tools(server)
    adapter.fail_tool("search_policy", RuntimeError("tool crashed"))
    with pytest.raises(RuntimeError):
        adapter.call_tool(server, "search_policy", {"query": "x"})
    with pytest.raises(RuntimeError):
        adapter.call_tool(server, "missing_handler", {})


def test_fake_adapter_plugs_into_registry():
    repo = InMemoryRepository()
    adapter = FakeToolAdapter()
    adapter.add_tool(
        "search_policy",
        lambda arguments: {"query": arguments["query"]},
        input_schema=QUERY_SCHEMA,
        output_schema=OUTPUT_SCHEMA,
    )
    registry = McpRegistry(repo, adapter=adapter, clock=FakeClock())
    server = registry.register_server(
        name="policy-tools",
        transport="stdio",
        endpoint="python -m policy_tools",
        version="1.0.0",
    )
    tools = registry.discover_server(server.id)
    assert [tool.name for tool in tools] == ["search_policy"]
    assert tools[0].schema_hash
    assert registry.ping_server(server.id).health == "connected"
    assert adapter.call_tool(server, "search_policy", {"query": "q"}).data == {"query": "q"}


def test_build_stdio_parameters_parses_endpoint_and_env_refs():
    server = make_server(
        endpoint='"/opt/my python" -m tools --flag "two words"',
        env_refs=["POLICY_DB_URL", "MISSING_REF"],
    )
    environ = {
        "PATH": "/usr/bin",
        "POLICY_DB_URL": "postgresql://example/db",
        "SECRET_TOKEN": "must-not-leak",
    }
    params = build_stdio_parameters(server, environ=environ)
    assert params.command == "/opt/my python"
    assert params.args == ["-m", "tools", "--flag", "two words"]
    assert params.env is not None
    assert params.env["POLICY_DB_URL"] == "postgresql://example/db"
    assert params.env.get("PATH") == "/usr/bin"
    assert "SECRET_TOKEN" not in params.env
    assert "MISSING_REF" not in params.env

    no_refs = build_stdio_parameters(make_server(env_refs=[]), environ=environ)
    assert no_refs.env is None

    with pytest.raises(ValueError):
        build_stdio_parameters(make_server(transport="streamable_http"), environ=environ)
    with pytest.raises(ValueError):
        build_stdio_parameters(make_server(endpoint="   "), environ=environ)


def test_stdio_adapter_implements_protocol_shape():
    adapter = StdioMcpAdapter(timeout_seconds=5.0)
    assert isinstance(adapter, ToolAdapter)
    assert callable(adapter.ping)
    assert callable(adapter.discover_tools)
    assert callable(adapter.call_tool)
    assert adapter.timeout_seconds == 5.0
