"""M5-T02 API contract tests: create/get/list immutable agent versions."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

from agent_platform.mcp.contracts import McpServer, ToolDefinition

PROMPT_REF = "sha256:" + "a" * 64


def _seed_tool(repo, *, name="search_policy", version="1.0.0", server_name="policy-tools"):
    server_id = str(uuid.uuid4())
    repo.create_mcp_server(
        McpServer(
            id=server_id,
            name=server_name,
            transport="stdio",
            endpoint="python -m policy_tools",
            version="1.0.0",
            env_refs=[],
            description=None,
            health="connected",
            health_checked_at=None,
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
    repo.create_tool_definition(
        ToolDefinition(
            id=str(uuid.uuid4()),
            server_id=server_id,
            name=name,
            version=version,
            input_schema={"type": "object"},
            output_schema={"type": "object"},
            schema_hash="b" * 64,
            risk_class="read_only",
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )


def _payload(**overrides):
    payload = {
        "version": "1.0.0",
        "model": "gpt-x",
        "prompt_ref": PROMPT_REF,
        "tools": [{"name": "search_policy", "version": "1.0.0"}],
        "settings": {"retrieval_k": 5},
    }
    payload.update(overrides)
    return payload


def test_create_get_list_version_returns_full_config_and_config_hash(env):
    _seed_tool(env.repo)
    _seed_tool(env.repo, name="query_sql", server_name="sql-tools")

    created = env.client.post(
        "/agents/rag-banking/versions",
        json=_payload(
            tools=[
                {"name": "query_sql", "version": "1.0.0"},
                {"name": "search_policy", "version": "1.0.0"},
            ]
        ),
    )
    assert created.status_code == 201, created.text
    body = created.json()
    uuid.UUID(body["id"])
    uuid.UUID(body["agent_id"])
    assert body["agent_name"] == "rag-banking"
    assert body["version"] == "1.0.0"
    assert body["model"] == "gpt-x"
    assert body["prompt_ref"] == PROMPT_REF
    assert body["tools"] == [
        {"name": "query_sql", "version": "1.0.0"},
        {"name": "search_policy", "version": "1.0.0"},
    ]
    assert body["settings"] == {"retrieval_k": 5}
    assert body["config_hash"] == hashlib.sha256(
        (
            '{"model":"gpt-x","prompt_ref":"'
            + PROMPT_REF
            + '","settings":{"retrieval_k":5},"tools":['
            + '{"name":"query_sql","version":"1.0.0"},'
            + '{"name":"search_policy","version":"1.0.0"}'
            + '],"version":"1.0.0"}'
        ).encode("utf-8")
    ).hexdigest()
    assert body["created_at"] == "2026-01-01T09:00:00Z"

    fetched = env.client.get(f"/agent-versions/{body['id']}")
    assert fetched.status_code == 200
    assert fetched.json() == body

    second = env.client.post(
        "/agents/rag-banking/versions",
        json=_payload(version="2.0.0", model="gpt-y", settings={}),
    )
    assert second.status_code == 201, second.text
    assert second.json()["agent_id"] == body["agent_id"]
    assert second.json()["config_hash"] != body["config_hash"]

    listing = env.client.get("/agents/rag-banking/versions")
    assert listing.status_code == 200
    assert listing.json()["count"] == 2
    assert [item["version"] for item in listing.json()["items"]] == ["1.0.0", "2.0.0"]
    assert listing.json()["items"][0] == body
    assert listing.json()["items"][1] == second.json()

    assert env.client.get("/agents/no-such-agent/versions").status_code == 404
    missing_agent = env.client.get("/agents/no-such-agent/versions").json()["error"]
    assert missing_agent["code"] == "agent_not_found"
    missing_version = env.client.get(f"/agent-versions/{uuid.uuid4()}")
    assert missing_version.status_code == 404
    assert missing_version.json()["error"]["code"] == "agent_version_not_found"
    malformed = env.client.get("/agent-versions/not-a-uuid")
    assert malformed.status_code == 404
    assert malformed.json()["error"]["code"] == "agent_version_not_found"


def test_same_config_gets_same_hash_and_duplicate_version_is_409(env):
    _seed_tool(env.repo)
    first = env.client.post("/agents/alpha/versions", json=_payload())
    assert first.status_code == 201
    other_agent = env.client.post("/agents/beta/versions", json=_payload())
    assert other_agent.status_code == 201
    assert other_agent.json()["config_hash"] == first.json()["config_hash"]

    # Same version again is a conflict even with the identical body.
    duplicate = env.client.post("/agents/alpha/versions", json=_payload())
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "version_exists"
    assert env.client.get("/agents/alpha/versions").json()["count"] == 1


def test_tool_references_and_request_validation(env):
    _seed_tool(env.repo)

    unknown_tool = env.client.post(
        "/agents/rag-banking/versions",
        json=_payload(tools=[{"name": "search_policy", "version": "9.9.9"}]),
    )
    assert unknown_tool.status_code == 422, unknown_tool.text
    assert unknown_tool.json()["error"]["code"] == "tool_reference_unknown"
    assert env.client.get("/agents/rag-banking/versions").status_code == 404

    bad_payloads = [
        _payload(prompt_ref="plain prompt text"),
        _payload(prompt_ref="sha256:" + "A" * 64),
        _payload(tools=[{"name": "search_policy"}]),
        _payload(tools=[{"name": "search_policy", "version": "1.0.0", "x": 1}]),
        _payload(tools=[{"name": " ", "version": "1.0.0"}]),
        _payload(extra_field=True),
        _payload(version=" "),
        _payload(model=""),
        _payload(settings="not-an-object"),
        {k: v for k, v in _payload().items() if k != "prompt_ref"},
    ]
    for bad in bad_payloads:
        response = env.client.post("/agents/rag-banking/versions", json=bad)
        assert response.status_code == 422, (bad, response.status_code, response.text)


def test_versions_are_immutable_no_mutation_routes(env):
    _seed_tool(env.repo)
    created = env.client.post("/agents/rag-banking/versions", json=_payload()).json()
    version_id = created["id"]
    for method in ("put", "patch", "delete"):
        response = getattr(env.client, method)(f"/agent-versions/{version_id}")
        assert response.status_code == 405
        assert (
            getattr(env.client, method)("/agents/rag-banking/versions").status_code
            == 405
        )
    fetched = env.client.get(f"/agent-versions/{version_id}").json()
    assert fetched == created
