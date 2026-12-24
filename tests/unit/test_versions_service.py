"""M5-T02 unit tests: immutable agent version service, config hash and prompt refs."""

from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime

import pytest

from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import InvalidRequest
from agent_platform.mcp.contracts import McpServer, ToolDefinition
from agent_platform.versions.contracts import (
    AgentVersion,
    prompt_ref_for_text,
    version_config_hash,
)
from agent_platform.versions.errors import (
    AgentNotFound,
    AgentVersionNotFound,
    ToolReferenceUnknown,
    VersionExists,
)
from agent_platform.versions.service import VersionService

PROMPT_REF = "sha256:" + "a" * 64


def _seed_tool(
    repo: InMemoryRepository,
    *,
    name: str = "search_policy",
    version: str = "1.0.0",
    server_name: str = "policy-tools",
) -> None:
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


def _service(repo: InMemoryRepository | None = None):
    repository = repo if repo is not None else InMemoryRepository()
    clock = FakeClock()
    return repository, clock, VersionService(repository, clock)


def _create(service: VersionService, **overrides) -> AgentVersion:
    payload = {
        "agent_name": "rag-banking",
        "version": "1.0.0",
        "model": "gpt-x",
        "prompt_ref": PROMPT_REF,
        "tools": [{"name": "search_policy", "version": "1.0.0"}],
        "settings": {"retrieval_k": 5},
    }
    payload.update(overrides)
    return service.create_version(**payload)


def test_config_hash_is_stable_and_changes_with_every_field():
    base = {
        "version": "1.0.0",
        "model": "gpt-x",
        "prompt_ref": PROMPT_REF,
        "tools": [{"name": "search_policy", "version": "1.0.0"}],
        "settings": {"retrieval_k": 5},
    }
    digest = version_config_hash(**base)
    assert len(digest) == 64
    assert digest == hashlib.sha256(
        (
            '{"model":"gpt-x","prompt_ref":"'
            + PROMPT_REF
            + '","settings":{"retrieval_k":5},'
            + '"tools":[{"name":"search_policy","version":"1.0.0"}],"version":"1.0.0"}'
        ).encode("utf-8")
    ).hexdigest()
    assert version_config_hash(**base) == digest
    # Dict key order does not matter for settings.
    assert (
        version_config_hash(**{**base, "settings": {"retrieval_k": 5, "top_p": 0.9}})
        == version_config_hash(
            **{**base, "settings": {"top_p": 0.9, "retrieval_k": 5}}
        )
    )
    variants = [
        {**base, "version": "1.0.1"},
        {**base, "model": "gpt-y"},
        {**base, "prompt_ref": prompt_ref_for_text("other prompt")},
        {**base, "tools": [{"name": "query_sql", "version": "1.0.0"}]},
        {**base, "settings": {"retrieval_k": 4}},
    ]
    assert all(version_config_hash(**variant) != digest for variant in variants)


def test_prompt_ref_convention_is_content_addressed_sha256_hex():
    text = "Answer only from the retrieved policy documents."
    ref = prompt_ref_for_text(text)
    assert ref == "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert ref.startswith("sha256:")
    assert len(ref) == len("sha256:") + 64
    assert prompt_ref_for_text(text) == ref
    assert prompt_ref_for_text(text + " ") != ref

    repo, _, service = _service()
    _seed_tool(repo)
    for bad in (
        "Answer only from documents",
        "sha256:" + "A" * 64,
        "sha256:" + "a" * 63,
        "sha256:" + "g" * 64,
        "prompt:v1",
        "",
    ):
        with pytest.raises(InvalidRequest):
            _create(service, prompt_ref=bad)


def test_create_list_get_reuses_agent_and_rejects_duplicate_version():
    repo, clock, service = _service()
    _seed_tool(repo)
    _seed_tool(repo, name="query_sql", server_name="sql-tools")

    first = _create(
        service,
        tools=[
            {"name": "query_sql", "version": "1.0.0"},
            {"name": "search_policy", "version": "1.0.0"},
        ],
    )
    assert uuid.UUID(first.id)
    assert uuid.UUID(first.agent_id)
    assert first.agent_name == "rag-banking"
    assert first.version == "1.0.0"
    assert first.model == "gpt-x"
    assert first.prompt_ref == PROMPT_REF
    # Tools are stored in canonical (name, version) order.
    assert first.tools == [
        {"name": "query_sql", "version": "1.0.0"},
        {"name": "search_policy", "version": "1.0.0"},
    ]
    assert first.settings == {"retrieval_k": 5}
    assert first.config_hash == version_config_hash(
        version="1.0.0",
        model="gpt-x",
        prompt_ref=PROMPT_REF,
        tools=first.tools,
        settings={"retrieval_k": 5},
    )
    assert first.created_at == clock.now()

    second = _create(
        service,
        version="1.1.0",
        model="gpt-y",
        settings={"retrieval_k": 7},
        tools=[
            {"name": "search_policy", "version": "1.0.0"},
            {"name": "query_sql", "version": "1.0.0"},
        ],
    )
    assert second.agent_id == first.agent_id
    assert second.config_hash != first.config_hash

    # The same semantic config under another agent yields the same hash; tool order
    # and settings object key order do not change the hash.
    other = _create(
        service,
        agent_name="other-agent",
        tools=list(reversed(first.tools)),
        settings={"retrieval_k": 5},
    )
    assert other.agent_id != first.agent_id
    assert other.config_hash == first.config_hash

    listed = service.list_versions("rag-banking")
    assert [item.version for item in listed] == ["1.0.0", "1.1.0"]
    assert listed[0].config_hash == first.config_hash
    assert service.get_version(first.id) == first

    with pytest.raises(VersionExists) as exc:
        _create(service, version="1.0.0", model="different-but-same-version")
    assert exc.value.code == "version_exists"
    assert exc.value.http_status == 409

    with pytest.raises(AgentNotFound) as missing:
        service.list_versions("no-such-agent")
    assert missing.value.code == "agent_not_found"
    with pytest.raises(AgentVersionNotFound) as missing_version:
        service.get_version(str(uuid.uuid4()))
    assert missing_version.value.code == "agent_version_not_found"
    with pytest.raises(AgentVersionNotFound):
        service.get_version("not-a-uuid")


def test_tool_references_must_exist_in_m4_tool_definitions():
    repo, _, service = _service()
    _seed_tool(repo, name="search_policy", version="1.0.0")

    with pytest.raises(ToolReferenceUnknown) as unknown:
        _create(service, tools=[{"name": "search_policy", "version": "9.9.9"}])
    assert unknown.value.code == "tool_reference_unknown"
    assert unknown.value.http_status == 422
    with pytest.raises(ToolReferenceUnknown):
        _create(service, tools=[{"name": "missing_tool", "version": "1.0.0"}])
    # A failed create must not leave an agent behind.
    with pytest.raises(AgentNotFound):
        service.list_versions("rag-banking")

    with pytest.raises(InvalidRequest):
        _create(
            service,
            tools=[
                {"name": "search_policy", "version": "1.0.0"},
                {"name": "search_policy", "version": "1.0.0"},
            ],
        )
    with pytest.raises(InvalidRequest):
        _create(service, tools=[{"name": "search_policy"}])


def test_validation_rejects_bad_names_versions_settings_and_shapes():
    repo, _, service = _service()
    _seed_tool(repo)
    bad_cases = [
        {"agent_name": " "},
        {"agent_name": "x" * 101},
        {"version": ""},
        {"version": "v" * 65},
        {"model": " "},
        {"model": "m" * 101},
        {"tools": "not-a-list"},
        {"tools": [{"name": "search_policy", "version": "1.0.0", "extra": 1}]},
        {"settings": []},
        {"settings": {"bad": float("nan")}},
        {"settings": {"bad": object()}},
        {"settings": {"blob": "x" * 20_000}},
    ]
    for overrides in bad_cases:
        with pytest.raises(InvalidRequest):
            _create(service, **overrides)
    with pytest.raises(AgentNotFound):
        service.list_versions("rag-banking")

    nested = _create(
        service, settings={"nested": {"ok": [1, 2.5, None, True, "x"]}}
    )
    assert nested.settings == {"nested": {"ok": [1, 2.5, None, True, "x"]}}
