"""M5-T03 integration tests: fixture-set persistence and pagination on PostgreSQL."""

from __future__ import annotations

import os
import uuid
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
from agent_platform.fixtures.contracts import FixtureInput, fixture_set_hash
from agent_platform.fixtures.loader import load_golden_fixtures
from agent_platform.fixtures.service import FixtureSetService

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
ITEMS = [
    {"name": "q-002", "payload": {"question": "limit?", "answer_hint": "50"}},
    {"name": "q-001", "payload": {"question": "fee?", "answer_hint": "5"}},
]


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
                "TRUNCATE TABLE diff_items, diff_jobs, fixtures, fixture_sets "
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


def test_fixture_sets_persist_items_hashes_and_pagination_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        repo = SqlRepository(Session)
        clock = FakeClock()
        settings = Settings.from_env()
        app = create_app(
            settings=settings, repository=repo, queue=_FakeQueue(), clock=clock
        )
        client = TestClient(app)

        created = client.post(
            "/fixture-sets",
            json={"name": "pg-demo", "source": "rag-banking-assistant", "items": ITEMS},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        expected_hash = fixture_set_hash(
            [
                FixtureInput(name="q-001", payload=ITEMS[1]["payload"]),
                FixtureInput(name="q-002", payload=ITEMS[0]["payload"]),
            ]
        )
        assert body["hash"] == expected_hash
        assert body["item_count"] == 2
        stored = repo.get_fixture_set(body["id"])
        assert stored is not None
        assert stored.hash == expected_hash
        assert stored.source == "rag-banking-assistant"
        assert repo.find_fixture_set_by_hash(expected_hash) == stored

        fixtures, total = repo.list_fixtures(body["id"], limit=1, offset=0)
        assert total == 2
        assert len(fixtures) == 1 and fixtures[0].name == "q-001"
        assert fixtures[0].payload == ITEMS[1]["payload"]
        fixtures2, total2 = repo.list_fixtures(body["id"], limit=10, offset=1)
        assert total2 == 2
        assert [item.name for item in fixtures2] == ["q-002"]
        assert fixtures2[0].payload == ITEMS[0]["payload"]

        detail = client.get(f"/fixture-sets/{body['id']}?limit=1&offset=1")
        assert detail.status_code == 200
        assert detail.json()["count"] == 2
        assert [item["name"] for item in detail.json()["items"]] == ["q-002"]
        assert detail.json()["items"][0]["payload"] == ITEMS[0]["payload"]

        golden = client.post(
            "/fixture-sets",
            json={"name": "pg-golden-smoke", "generator": "rag_golden_set", "subset": "smoke"},
        )
        assert golden.status_code == 201, golden.text
        golden_body = golden.json()
        assert golden_body["item_count"] == 5
        assert golden_body["hash"] == fixture_set_hash(load_golden_fixtures("smoke"))
        page = client.get(f"/fixture-sets/{golden_body['id']}?limit=2&offset=3").json()
        assert [item["name"] for item in page["items"]] == ["q-013", "q-016"]
        assert page["items"][0]["payload"]["family"] == "process"

        assert client.get(f"/fixture-sets/{uuid.uuid4()}").status_code == 404

        # A second service instance reads the same rows through PostgreSQL.
        service = FixtureSetService(repo, clock, settings)
        listed = service.list_fixture_sets()
        assert {item.id for item in listed} == {body["id"], golden_body["id"]}
        assert service.get_fixture_set(body["id"]).hash == expected_hash
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            _truncate(engine)
            engine.dispose()
