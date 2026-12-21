from __future__ import annotations

import types

import pytest
from fastapi.testclient import TestClient

from agent_platform.api.app import create_app
from agent_platform.mcp.contracts import DiscoveredTool

SERVER_PAYLOAD = {
    "name": "policy-tools",
    "transport": "stdio",
    "endpoint": "python -m policy_tools",
    "version": "1.0.0",
    "env_refs": ["POLICY_DB_URL"],
    "description": "fixture",
}

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}


class FakeMcpAdapter:
    def __init__(self) -> None:
        self.ping_ok = True
        self.discover_error: Exception | None = None
        self.tools = [
            DiscoveredTool(
                name="search_policy",
                input_schema=SEARCH_SCHEMA,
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

    def ping(self, server):
        return self.ping_ok

    def discover_tools(self, server):
        if self.discover_error is not None:
            raise self.discover_error
        return list(self.tools)


@pytest.fixture
def mcp_env(test_settings, clock, repo, queue):
    adapter = FakeMcpAdapter()
    app = create_app(
        settings=test_settings,
        repository=repo,
        queue=queue,
        clock=clock,
        mcp_adapter=adapter,
    )
    return types.SimpleNamespace(
        client=TestClient(app), repo=repo, clock=clock, adapter=adapter, app=app
    )


def test_default_app_wires_real_stdio_adapter(env):
    from agent_platform.mcp.adapters.stdio import StdioMcpAdapter

    assert isinstance(env.app.state.mcp_registry.adapter, StdioMcpAdapter)


def test_register_and_list_servers_duplicate_and_validation(mcp_env):
    created = mcp_env.client.post("/mcp/servers", json=SERVER_PAYLOAD)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == "policy-tools"
    assert body["transport"] == "stdio"
    assert body["endpoint"] == "python -m policy_tools"
    assert body["version"] == "1.0.0"
    assert body["env_refs"] == ["POLICY_DB_URL"]
    assert body["description"] == "fixture"
    assert body["health"] == "unknown"
    assert body["health_checked_at"] is None
    assert body["created_at"] == "2026-01-01T09:00:00Z"
    assert mcp_env.repo.get_mcp_server(body["id"]) is not None

    duplicate = mcp_env.client.post("/mcp/servers", json=SERVER_PAYLOAD)
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "mcp_server_exists"

    second = mcp_env.client.post(
        "/mcp/servers", json={**SERVER_PAYLOAD, "name": "alpha-tools", "version": "2.0.0"}
    )
    assert second.status_code == 201
    listing = mcp_env.client.get("/mcp/servers")
    assert listing.status_code == 200
    assert listing.json()["count"] == 2
    assert [item["name"] for item in listing.json()["items"]] == [
        "alpha-tools",
        "policy-tools",
    ]

    for bad in (
        {**SERVER_PAYLOAD, "name": "bad-1", "transport": "http"},
        {**SERVER_PAYLOAD, "name": "bad-2", "endpoint": ""},
        {**SERVER_PAYLOAD, "name": "bad-3", "env_refs": ["not-a-name"]},
        {**SERVER_PAYLOAD, "name": "bad-4", "extra_field": 1},
        {k: v for k, v in SERVER_PAYLOAD.items() if k != "endpoint"} | {"name": "bad-5"},
    ):
        resp = mcp_env.client.post("/mcp/servers", json=bad)
        assert resp.status_code == 422, (bad, resp.status_code, resp.text)
    assert mcp_env.client.get("/mcp/servers").json()["count"] == 2


def test_health_ping_updates_server_and_unknown_returns_404(mcp_env):
    created = mcp_env.client.post("/mcp/servers", json=SERVER_PAYLOAD).json()
    server_id = created["id"]

    connected = mcp_env.client.post(f"/mcp/servers/{server_id}/health")
    assert connected.status_code == 200
    assert connected.json()["health"] == "connected"
    assert connected.json()["health_checked_at"] == "2026-01-01T09:00:00Z"

    mcp_env.adapter.ping_ok = False
    unhealthy = mcp_env.client.post(f"/mcp/servers/{server_id}/health")
    assert unhealthy.status_code == 200
    assert unhealthy.json()["health"] == "unhealthy"

    missing = mcp_env.client.post(
        "/mcp/servers/00000000-0000-0000-0000-000000000000/health"
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "mcp_server_not_found"


def test_discover_and_list_tools_with_schema_hash_and_conflicts(mcp_env):
    created = mcp_env.client.post("/mcp/servers", json=SERVER_PAYLOAD).json()
    server_id = created["id"]

    discovered = mcp_env.client.post(f"/mcp/servers/{server_id}/discover")
    assert discovered.status_code == 200, discovered.text
    body = discovered.json()
    assert body["count"] == 2
    assert body["server"]["health"] == "connected"
    assert body["server"]["health_checked_at"] == "2026-01-01T09:00:00Z"
    tools = body["tools"]
    assert [tool["name"] for tool in tools] == ["search_policy", "query_sql"]
    assert all(tool["version"] == "1.0.0" for tool in tools)
    assert all(len(tool["schema_hash"]) == 64 for tool in tools)
    assert tools[0]["input_schema"] == SEARCH_SCHEMA
    assert tools[0]["risk_class"] == "read_only"

    by_server_name = mcp_env.client.get("/tools", params={"server": "policy-tools"})
    assert by_server_name.status_code == 200
    assert by_server_name.json()["count"] == 2
    by_id_and_name = mcp_env.client.get(
        "/tools", params={"server": server_id, "name": "query_sql"}
    )
    assert [tool["id"] for tool in by_id_and_name.json()["items"]] == [tools[1]["id"]]
    assert mcp_env.client.get("/tools", params={"name": "missing"}).json()["count"] == 0
    assert mcp_env.client.get("/tools", params={"server": "missing"}).json()["count"] == 0

    # Repeated discovery with identical schema is idempotent.
    repeat = mcp_env.client.post(f"/mcp/servers/{server_id}/discover")
    assert repeat.status_code == 200
    assert [tool["id"] for tool in repeat.json()["tools"]] == [tool["id"] for tool in tools]

    # Changed schema for the same tool version conflicts with 409.
    mcp_env.adapter.tools = [
        DiscoveredTool(
            name="search_policy",
            input_schema={**SEARCH_SCHEMA, "additionalProperties": False},
            output_schema={"type": "object"},
        )
    ]
    conflict = mcp_env.client.post(f"/mcp/servers/{server_id}/discover")
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "tool_version_conflict"

    missing = mcp_env.client.post(
        "/mcp/servers/00000000-0000-0000-0000-000000000000/discover"
    )
    assert missing.status_code == 404


def test_discover_malformed_schema_422_and_unhealthy_server_502(mcp_env):
    server = mcp_env.client.post("/mcp/servers", json=SERVER_PAYLOAD).json()
    server_id = server["id"]

    mcp_env.adapter.tools = [
        DiscoveredTool(name="bad", input_schema={"type": "not-valid"}, output_schema={})
    ]
    malformed = mcp_env.client.post(f"/mcp/servers/{server_id}/discover")
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "invalid_request"
    assert mcp_env.client.get("/tools", params={"server": server_id}).json()["count"] == 0

    mcp_env.adapter.discover_error = RuntimeError("connection refused")
    unhealthy = mcp_env.client.post(f"/mcp/servers/{server_id}/discover")
    assert unhealthy.status_code == 502
    assert unhealthy.json()["error"]["code"] == "server_unavailable"
    servers = mcp_env.client.get("/mcp/servers").json()["items"]
    assert servers[0]["health"] == "unhealthy"
    assert servers[0]["health_checked_at"] == "2026-01-01T09:00:00Z"
