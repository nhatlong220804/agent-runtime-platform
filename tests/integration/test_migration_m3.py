"""M3-T01 migration tests against a real PostgreSQL 16 database.

Proves that `alembic upgrade head` creates the trigger identity columns, the partial unique
index on `runs.trigger_key` and the `schedules` table, and that `alembic downgrade 0001_initial`
removes only those M3 objects while preserving existing M1 run history.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.models import ScheduleRow
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.models import new_run

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
BASE_REVISION = "0001_initial"


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


def test_m3_migration_upgrade_downgrade_is_clean_on_postgres():
    cfg = _config()
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(
                text("TRUNCATE TABLE run_events, runs, schedules RESTART IDENTITY CASCADE")
            )
        insp = inspect(engine)
        assert "schedules" in insp.get_table_names()

        run_columns = {c["name"]: c for c in insp.get_columns("runs")}
        assert run_columns["trigger_type"]["nullable"] is False
        assert run_columns["trigger_key"]["nullable"] is True
        assert run_columns["schedule_id"]["nullable"] is True
        for column in ("attempt_token", "lease_owner", "lease_expires_at", "trace_id"):
            assert run_columns[column]["nullable"] is True

        schedule_columns = {c["name"] for c in insp.get_columns("schedules")}
        assert schedule_columns == {
            "id",
            "agent_name",
            "agent_version",
            "cron_expr",
            "timezone",
            "input",
            "timeout_seconds",
            "max_attempts",
            "enabled",
            "next_run_at",
            "last_slot_utc",
            "created_at",
            "updated_at",
        }
        schedule_indexes = {ix["name"] for ix in insp.get_indexes("schedules")}
        assert "ix_schedules_enabled_next_run_at" in schedule_indexes

        run_indexes = {ix["name"]: ix for ix in insp.get_indexes("runs")}
        assert run_indexes["ux_runs_trigger_key"]["unique"] is True
        assert "ix_runs_status_lease_expires" in run_indexes

        with engine.connect() as conn:
            indexdef = conn.execute(
                text(
                    "SELECT indexdef FROM pg_indexes "
                    "WHERE tablename = 'runs' AND indexname = 'ux_runs_trigger_key'"
                )
            ).scalar_one()
            assert "UNIQUE INDEX ux_runs_trigger_key" in indexdef
            assert "WHERE (trigger_key IS NOT NULL)" in indexdef
            fk_target = conn.execute(
                text(
                    "SELECT confrelid::regclass::text FROM pg_constraint "
                    "WHERE conname = 'fk_runs_schedule_id_schedules'"
                )
            ).scalar_one()
            assert fk_target == "schedules"

        # Seed one M1-style run and one schedule-linked cron run: downgrade must remove only
        # M3 objects and keep both run rows.
        Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        repo = SqlRepository(Session)
        now = datetime(2026, 1, 1, tzinfo=UTC)
        m1_run, m1_events = new_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "m1"},
            timeout_seconds=30,
            max_attempts=3,
            idempotency_key=f"key-{uuid.uuid4().hex[:8]}",
            now=now,
        )
        repo.create_run(m1_run, m1_events)

        schedule_id = str(uuid.uuid4())
        with Session() as session:
            session.add(
                ScheduleRow(
                    id=schedule_id,
                    agent_name="echo",
                    agent_version="0.1.0",
                    cron_expr="0 * * * *",
                    timezone="UTC",
                    input={"message": "hi"},
                    timeout_seconds=30,
                    max_attempts=3,
                    enabled=True,
                    next_run_at=now,
                    last_slot_utc=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.commit()

        cron_key = f"cron|{schedule_id}|2026-01-01T00:00:00Z"
        cron_run, cron_events = new_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "hi"},
            timeout_seconds=30,
            max_attempts=3,
            idempotency_key=f"key-{uuid.uuid4().hex[:8]}",
            now=now,
            trigger_type="cron",
            trigger_key=cron_key,
            schedule_id=schedule_id,
        )
        stored = repo.create_run(cron_run, cron_events)
        assert repo.get_run(stored.id).schedule_id == schedule_id
        assert repo.find_by_trigger_key(cron_key).id == stored.id

        engine.dispose()
        command.downgrade(cfg, BASE_REVISION)

        insp = inspect(engine)
        downgraded_columns = {c["name"] for c in insp.get_columns("runs")}
        assert "trigger_key" not in downgraded_columns
        assert "schedule_id" not in downgraded_columns
        for column in ("attempt_token", "lease_owner", "lease_expires_at", "trace_id"):
            assert column not in downgraded_columns
        assert "schedules" not in insp.get_table_names()
        downgraded_indexes = {ix["name"] for ix in insp.get_indexes("runs")}
        assert "ux_runs_trigger_key" not in downgraded_indexes
        assert "ix_runs_status_lease_expires" not in downgraded_indexes
        assert "fk_runs_schedule_id_schedules" not in {
            fk["name"] for fk in insp.get_foreign_keys("runs")
        }
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM runs")).scalar_one() == 2
            row = conn.execute(
                text("SELECT trigger_type FROM runs WHERE id = :id"), {"id": m1_run.id}
            ).one()
            assert row[0] == "api"

        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert "trigger_key" in {c["name"] for c in insp.get_columns("runs")}
        assert "schedules" in insp.get_table_names()
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM runs")).scalar_one() == 2
            row = conn.execute(
                text("SELECT trigger_key FROM runs WHERE id = :id"), {"id": m1_run.id}
            ).one()
            assert row[0] is None
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            with engine.begin() as conn:
                conn.execute(
                    text("TRUNCATE TABLE run_events, runs RESTART IDENTITY CASCADE")
                )
                conn.execute(text("DELETE FROM schedules"))
            engine.dispose()
