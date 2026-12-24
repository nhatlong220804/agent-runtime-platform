"""M5-T02 integration tests: version registry persistence on PostgreSQL."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.api.app import create_app
from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.mcp.contracts import McpServer, ToolDefinition
from agent_platform.versions.service import VersionService

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
PROMPT_REF = "sha256:" + "c" * 64


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


def _truncate(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE diff_items, diff_jobs, fixtures, fixture_sets, "
                "agent_versions, agents, tool_definitions, mcp_servers "
                "RESTART IDENTITY CASCADE"
            )
        )


class _FakeQueue:
    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        pass

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        pass

    def ping(self) -> bool:
        return True


def test_version_registry_api_persists_immutable_versions_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        repo = SqlRepository(Session)
        clock = FakeClock()
        now = datetime(2026, 1, 1, tzinfo=UTC)
        server_id = str(uuid.uuid4())
        repo.create_mcp_server(
            McpServer(
                id=server_id,
                name="policy-tools",
                transport="stdio",
                endpoint="python -m policy_tools",
                version="1.0.0",
                env_refs=[],
                description=None,
                health="connected",
                health_checked_at=None,
                created_at=now,
            )
        )
        repo.create_tool_definition(
            ToolDefinition(
                id=str(uuid.uuid4()),
                server_id=server_id,
                name="search_policy",
                version="1.0.0",
                input_schema={"type": "object"},
                output_schema={"type": "object"},
                schema_hash="d" * 64,
                risk_class="read_only",
                created_at=now,
            )
        )

        settings = Settings.from_env()
        app = create_app(
            settings=settings, repository=repo, queue=_FakeQueue(), clock=clock
        )
        client = TestClient(app)
        payload = {
            "version": "1.0.0",
            "model": "gpt-x",
            "prompt_ref": PROMPT_REF,
            "tools": [{"name": "search_policy", "version": "1.0.0"}],
            "settings": {"retrieval_k": 5, "nested": {"flag": True}},
        }
        created = client.post("/agents/rag-banking/versions", json=payload)
        assert created.status_code == 201, created.text
        body = created.json()
        assert len(body["config_hash"]) == 64
        assert body["settings"] == payload["settings"]

        stored = repo.get_agent_version(body["id"])
        assert stored is not None
        assert stored.agent_name == "rag-banking"
        assert stored.config_hash == body["config_hash"]
        assert stored.tools == payload["tools"]
        assert repo.get_agent_by_name("rag-banking") is not None
        assert repo.find_tool_definition("search_policy", "1.0.0") is not None
        assert repo.find_tool_definition("search_policy", "9.9.9") is None

        duplicate = client.post("/agents/rag-banking/versions", json=payload)
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "version_exists"

        second = client.post(
            "/agents/rag-banking/versions",
            json={**payload, "version": "1.1.0", "settings": {"retrieval_k": 8}},
        )
        assert second.status_code == 201, second.text
        assert second.json()["agent_id"] == body["agent_id"]
        assert second.json()["config_hash"] != body["config_hash"]

        unknown_tool = client.post(
            "/agents/rag-banking/versions",
            json={
                **payload,
                "version": "2.0.0",
                "tools": [{"name": "search_policy", "version": "9.9.9"}],
            },
        )
        assert unknown_tool.status_code == 422
        assert unknown_tool.json()["error"]["code"] == "tool_reference_unknown"

        listed = client.get("/agents/rag-banking/versions")
        assert listed.status_code == 200
        assert [item["version"] for item in listed.json()["items"]] == [
            "1.0.0",
            "1.1.0",
        ]
        fetched = client.get(f"/agent-versions/{body['id']}")
        assert fetched.status_code == 200
        assert fetched.json() == body
        assert client.get(f"/agent-versions/{uuid.uuid4()}").status_code == 404

        # A second service instance reads the same rows from PostgreSQL.
        service = VersionService(repo, clock)
        assert [v.version for v in service.list_versions("rag-banking")] == [
            "1.0.0",
            "1.1.0",
        ]
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            _truncate(engine)
            engine.dispose()
