"""M5-T01 migration tests: agents, immutable versions, fixtures, diff tables, run FK."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, delete, inspect, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.models import (
    AgentRow,
    AgentVersionRow,
    DiffItemRow,
    DiffJobRow,
    FixtureRow,
    FixtureSetRow,
)
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.models import new_run

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
BASE_REVISION = "0009_m4_budgets"

_TABLES = (
    "diff_items, diff_jobs, fixtures, fixture_sets, agent_versions, agents, "
    "run_events, runs"
)


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


def _truncate(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {_TABLES} RESTART IDENTITY CASCADE"))


def test_m5_registry_migration_upgrade_downgrade_is_clean_on_postgres():
    cfg = _config()
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        command.upgrade(cfg, "head")
        _truncate(engine)
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        assert {
            "agents",
            "agent_versions",
            "fixture_sets",
            "fixtures",
            "diff_jobs",
            "diff_items",
        } <= tables

        assert {c["name"] for c in insp.get_columns("agents")} == {
            "id",
            "name",
            "created_at",
        }
        assert {c["name"] for c in insp.get_columns("agent_versions")} == {
            "id",
            "agent_id",
            "version",
            "model",
            "prompt_ref",
            "tools",
            "settings",
            "config_hash",
            "created_at",
        }
        assert {c["name"] for c in insp.get_columns("fixture_sets")} == {
            "id",
            "name",
            "source",
            "item_count",
            "hash",
            "created_at",
        }
        assert {c["name"] for c in insp.get_columns("fixtures")} == {
            "id",
            "set_id",
            "name",
            "payload",
            "payload_hash",
        }
        assert {c["name"] for c in insp.get_columns("diff_jobs")} == {
            "id",
            "base_version_id",
            "candidate_version_id",
            "fixture_set_id",
            "status",
            "settings",
            "summary",
            "provenance",
            "error_code",
            "created_at",
            "started_at",
            "finished_at",
        }
        assert {c["name"] for c in insp.get_columns("diff_items")} == {
            "id",
            "diff_id",
            "fixture_id",
            "base_run_id",
            "candidate_run_id",
            "outcome_base",
            "outcome_candidate",
            "latency_base_ms",
            "latency_candidate_ms",
            "cost_base",
            "cost_candidate",
            "tokens_base",
            "tokens_candidate",
            "flags",
            "explanation_codes",
            "excluded_side",
            "exclusion_reason",
        }

        run_columns = {c["name"]: c for c in insp.get_columns("runs")}
        assert "agent_version_id" in run_columns
        assert run_columns["agent_version_id"]["nullable"] is True

        version_uniques = {
            uc["name"]: uc for uc in insp.get_unique_constraints("agent_versions")
        }
        assert version_uniques["uq_agent_versions_agent_version"]["column_names"] == [
            "agent_id",
            "version",
        ]
        assert "uq_agents_name" in {
            uc["name"] for uc in insp.get_unique_constraints("agents")
        }
        fixture_uniques = {
            uc["name"]: uc for uc in insp.get_unique_constraints("fixtures")
        }
        assert fixture_uniques["uq_fixtures_set_name"]["column_names"] == [
            "set_id",
            "name",
        ]
        item_uniques = {
            uc["name"]: uc for uc in insp.get_unique_constraints("diff_items")
        }
        assert item_uniques["uq_diff_items_diff_fixture"]["column_names"] == [
            "diff_id",
            "fixture_id",
        ]

        diff_checks = {
            ck["name"]: ck for ck in insp.get_check_constraints("diff_jobs")
        }
        assert "ck_diff_jobs_status" in diff_checks
        assert "succeeded" in diff_checks["ck_diff_jobs_status"]["sqltext"]
        assert "failed" in diff_checks["ck_diff_jobs_status"]["sqltext"]

        run_fks = {fk["name"]: fk for fk in insp.get_foreign_keys("runs")}
        assert run_fks["fk_runs_agent_version_id_agent_versions"][
            "referred_table"
        ] == "agent_versions"
        version_fks = {
            fk["name"]: fk for fk in insp.get_foreign_keys("agent_versions")
        }
        assert version_fks["fk_agent_versions_agent_id_agents"][
            "referred_table"
        ] == "agents"
        with engine.connect() as conn:
            trigger = conn.execute(
                text(
                    "SELECT tgname FROM pg_trigger "
                    "WHERE tgname = 'trg_agent_versions_immutable'"
                )
            ).scalar_one_or_none()
            function = conn.execute(
                text(
                    "SELECT proname FROM pg_proc "
                    "WHERE proname = 'prevent_agent_version_mutation'"
                )
            ).scalar_one_or_none()
        assert trigger == "trg_agent_versions_immutable"
        assert function == "prevent_agent_version_mutation"

        # Seed one existing M4-style run: downgrade must remove only M5 objects/column.
        Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        repo = SqlRepository(Session)
        run, events = new_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "m4 run survives m5 downgrade"},
            timeout_seconds=30,
            max_attempts=3,
            idempotency_key=f"m5-keep-{uuid.uuid4().hex[:8]}",
            now=datetime(2026, 1, 1, tzinfo=UTC),
        )
        repo.create_run(run, events)

        engine.dispose()
        command.downgrade(cfg, BASE_REVISION)
        insp = inspect(engine)
        downgraded = set(insp.get_table_names())
        for table in (
            "agents",
            "agent_versions",
            "fixture_sets",
            "fixtures",
            "diff_jobs",
            "diff_items",
        ):
            assert table not in downgraded
        assert "runs" in downgraded
        assert "agent_version_id" not in {
            c["name"] for c in insp.get_columns("runs")
        }
        with engine.connect() as conn:
            count = conn.execute(
                text("SELECT count(*) FROM runs WHERE id = :rid"), {"rid": run.id}
            ).scalar_one()
            assert count == 1
            trigger = conn.execute(
                text(
                    "SELECT tgname FROM pg_trigger "
                    "WHERE tgname = 'trg_agent_versions_immutable'"
                )
            ).scalar_one_or_none()
            function = conn.execute(
                text(
                    "SELECT proname FROM pg_proc "
                    "WHERE proname = 'prevent_agent_version_mutation'"
                )
            ).scalar_one_or_none()
        assert trigger is None
        assert function is None

        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert {"agents", "agent_versions", "diff_jobs", "diff_items"} <= set(
            insp.get_table_names()
        )
        assert "agent_version_id" in {
            c["name"] for c in insp.get_columns("runs")
        }
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            _truncate(engine)
            engine.dispose()


def test_m5_agent_version_immutability_constraints_and_cascades_on_postgres():
    cfg = _config()
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        command.upgrade(cfg, "head")
        _truncate(engine)
        now = datetime(2026, 1, 1, tzinfo=UTC)

        agent_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        with Session() as session:
            session.add(AgentRow(id=agent_id, name="rag-banking", created_at=now))
            session.commit()
        with Session() as session:
            session.add(AgentRow(id=str(uuid.uuid4()), name="rag-banking", created_at=now))
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

        with Session() as session:
            session.add(
                AgentVersionRow(
                    id=version_id,
                    agent_id=agent_id,
                    version="1.0.0",
                    model="gpt-x",
                    prompt_ref="sha256:" + "a" * 64,
                    tools=[{"name": "search_policy", "version": "1.0.0"}],
                    settings={"retrieval_k": 5},
                    config_hash="1" * 64,
                    created_at=now,
                )
            )
            session.commit()

        with Session() as session:
            session.add(
                AgentVersionRow(
                    id=str(uuid.uuid4()),
                    agent_id=agent_id,
                    version="1.0.0",
                    model="other",
                    prompt_ref="sha256:" + "b" * 64,
                    tools=[],
                    settings={},
                    config_hash="2" * 64,
                    created_at=now,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

        # UPDATE and DELETE on agent_versions are blocked by the DB trigger.
        with Session() as session:
            with pytest.raises(IntegrityError):
                session.execute(
                    update(AgentVersionRow)
                    .where(AgentVersionRow.id == version_id)
                    .values(model="mutated")
                )
            session.rollback()
        with Session() as session:
            with pytest.raises(IntegrityError):
                session.execute(
                    update(AgentVersionRow)
                    .where(AgentVersionRow.id == version_id)
                    .values(config_hash="f" * 64)
                )
            session.rollback()
        with Session() as session:
            with pytest.raises(IntegrityError):
                session.execute(
                    delete(AgentVersionRow).where(AgentVersionRow.id == version_id)
                )
            session.rollback()
        with Session() as session:
            stored = session.get(AgentVersionRow, version_id)
            assert stored is not None
            assert stored.model == "gpt-x"
            assert stored.config_hash == "1" * 64
            assert stored.tools == [{"name": "search_policy", "version": "1.0.0"}]

        fixture_set_id = str(uuid.uuid4())
        fixture_id = str(uuid.uuid4())
        with Session() as session:
            session.add(
                FixtureSetRow(
                    id=fixture_set_id,
                    name="rag-golden-subset",
                    source="rag-banking-assistant",
                    item_count=2,
                    hash="3" * 64,
                    created_at=now,
                )
            )
            session.commit()
        with Session() as session:
            session.add(
                FixtureRow(
                    id=fixture_id,
                    set_id=fixture_set_id,
                    name="q-001",
                    payload={"question": "What is the late fee?"},
                    payload_hash="4" * 64,
                )
            )
            session.commit()
        with Session() as session:
            session.add(
                FixtureRow(
                    id=str(uuid.uuid4()),
                    set_id=fixture_set_id,
                    name="q-001",
                    payload={"question": "duplicate"},
                    payload_hash="5" * 64,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

        diff_id = str(uuid.uuid4())
        with Session() as session:
            session.add(
                DiffJobRow(
                    id=diff_id,
                    base_version_id=version_id,
                    candidate_version_id=version_id,
                    fixture_set_id=fixture_set_id,
                    status="bogus",
                    settings={"concurrency": 1},
                    created_at=now,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
        with Session() as session:
            session.add(
                DiffJobRow(
                    id=diff_id,
                    base_version_id=version_id,
                    candidate_version_id=version_id,
                    fixture_set_id=fixture_set_id,
                    status="queued",
                    settings={"concurrency": 1},
                    summary=None,
                    provenance=None,
                    error_code=None,
                    created_at=now,
                    started_at=None,
                    finished_at=None,
                )
            )
            session.commit()

        item_id = str(uuid.uuid4())
        with Session() as session:
            session.add(
                DiffItemRow(
                    id=item_id,
                    diff_id=diff_id,
                    fixture_id=fixture_id,
                    outcome_base="answered",
                    outcome_candidate="answered",
                    flags=["cost_delta"],
                    explanation_codes=["cost_delta_above_threshold"],
                )
            )
            session.commit()
        with Session() as session:
            stored_item = session.get(DiffItemRow, item_id)
            assert stored_item is not None
            assert stored_item.flags == ["cost_delta"]
            assert stored_item.explanation_codes == ["cost_delta_above_threshold"]
        with Session() as session:
            session.add(
                DiffItemRow(
                    id=str(uuid.uuid4()),
                    diff_id=diff_id,
                    fixture_id=fixture_id,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()

        # Deleting a diff job cascades its diff_items.
        with Session() as session:
            session.execute(delete(DiffJobRow).where(DiffJobRow.id == diff_id))
            session.commit()
        with Session() as session:
            assert session.get(DiffItemRow, item_id) is None

        # runs.agent_version_id is nullable, FK-checked and assignable.
        repo = SqlRepository(Session)
        run, events = new_run(
            agent_name="echo",
            agent_version="1.0.0",
            input={"message": "m5 run link"},
            timeout_seconds=30,
            max_attempts=3,
            idempotency_key=f"m5-run-{uuid.uuid4().hex[:8]}",
            now=now,
        )
        repo.create_run(run, events)
        with engine.begin() as conn:
            assert (
                conn.execute(
                    text("SELECT agent_version_id FROM runs WHERE id = :rid"),
                    {"rid": run.id},
                ).scalar_one()
                is None
            )
        with engine.begin() as conn:
            with pytest.raises(IntegrityError):
                conn.execute(
                    text(
                        "UPDATE runs SET agent_version_id = :vid WHERE id = :rid"
                    ),
                    {"vid": str(uuid.uuid4()), "rid": run.id},
                )
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE runs SET agent_version_id = :vid WHERE id = :rid"),
                {"vid": version_id, "rid": run.id},
            )
        with engine.connect() as conn:
            linked = conn.execute(
                text("SELECT agent_version_id FROM runs WHERE id = :rid"),
                {"rid": run.id},
            ).scalar_one()
        assert str(linked) == version_id
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            _truncate(engine)
            engine.dispose()
