"""M4-T04 integration test: real MCP stdio adapter against a real MCP SDK server."""

from __future__ import annotations

import json
import shlex
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_platform.mcp.adapters.stdio import StdioMcpAdapter
from agent_platform.mcp.contracts import McpServer

pytestmark = pytest.mark.integration

FIXTURE = Path(__file__).with_name("mcp_stdio_server.py")


def _fixture_server() -> McpServer:
    return McpServer(
        id=str(uuid.uuid4()),
        name="mcp-stdio-fixture",
        transport="stdio",
        endpoint=shlex.join([sys.executable, str(FIXTURE)]),
        version="1.0.0",
        env_refs=[],
        description="real MCP SDK stdio fixture",
        health="unknown",
        health_checked_at=None,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_stdio_adapter_ping_discover_and_call_real_mcp_server():
    adapter = StdioMcpAdapter(timeout_seconds=20.0)
    server = _fixture_server()

    assert adapter.ping(server) is True

    tools = adapter.discover_tools(server)
    by_name = {tool.name: tool for tool in tools}
    assert {"search_policy", "query_sql"} <= set(by_name)
    search = by_name["search_policy"]
    assert search.input_schema["type"] == "object"
    assert "query" in search.input_schema["properties"]
    assert "k" in search.input_schema["properties"]
    assert search.output_schema
    assert by_name["query_sql"].input_schema["properties"].get("sql")

    result = adapter.call_tool(
        server, "search_policy", {"query": "late fee policy", "k": 2}
    )
    assert result.is_error is False
    assert result.error_code is None
    payload = json.dumps(result.data, sort_keys=True)
    assert "late fee policy" in payload
    assert "doc-2" in payload
    assert "doc-3" not in payload

    sql_result = adapter.call_tool(server, "query_sql", {"sql": "SELECT 42"})
    assert sql_result.is_error is False
    assert "SELECT 42" in json.dumps(sql_result.data, sort_keys=True)

    bad_server = McpServer(
        id=str(uuid.uuid4()),
        name="missing-command",
        transport="stdio",
        endpoint=shlex.join([sys.executable, "-c", "import sys; sys.exit(3)"]),
        version="1.0.0",
        env_refs=[],
        description=None,
        health="unknown",
        health_checked_at=None,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert adapter.ping(bad_server) is False
