"""M4-T02 registry/policy migration tests against a real PostgreSQL 16 database.

Proves that `alembic upgrade head` creates `mcp_servers`, `tool_definitions` and `policy_rules`
with the design constraints, that duplicate tool versions and invalid policy effects are rejected
by the database, and that downgrading to `0004_m3_trace` removes only the M4 tables.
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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.models import McpServerRow, PolicyRuleRow, ToolDefinitionRow

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
BASE_REVISION = "0004_m3_trace"


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


def test_m4_registry_migration_upgrade_downgrade_is_clean_on_postgres():
    cfg = _config()
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE policy_rules, tool_definitions, mcp_servers "
                    "RESTART IDENTITY CASCADE"
                )
            )
        insp = inspect(engine)
        tables = set(insp.get_table_names())
        assert {"mcp_servers", "tool_definitions", "policy_rules"} <= tables

        server_columns = {c["name"]: c for c in insp.get_columns("mcp_servers")}
        assert set(server_columns) == {
            "id",
            "name",
            "transport",
            "endpoint",
            "version",
            "env_refs",
            "description",
            "health",
            "health_checked_at",
            "created_at",
        }
        assert server_columns["name"]["nullable"] is False
        assert server_columns["endpoint"]["nullable"] is False
        assert server_columns["description"]["nullable"] is True
        assert server_columns["health_checked_at"]["nullable"] is True
        server_uniques = {
            uc["name"]: uc for uc in insp.get_unique_constraints("mcp_servers")
        }
        assert "uq_mcp_servers_name" in server_uniques

        tool_columns = {c["name"]: c for c in insp.get_columns("tool_definitions")}
        assert set(tool_columns) == {
            "id",
            "server_id",
            "name",
            "version",
            "input_schema",
            "output_schema",
            "schema_hash",
            "risk_class",
            "created_at",
        }
        assert tool_columns["server_id"]["nullable"] is False
        assert tool_columns["schema_hash"]["nullable"] is False
        tool_uniques = {
            uc["name"]: uc for uc in insp.get_unique_constraints("tool_definitions")
        }
        unique = tool_uniques["uq_tool_definitions_server_name_version"]
        assert unique["column_names"] == ["server_id", "name", "version"]
        tool_fks = {fk["name"]: fk for fk in insp.get_foreign_keys("tool_definitions")}
        assert tool_fks["fk_tool_definitions_server_id_mcp_servers"]["referred_table"] == (
            "mcp_servers"
        )
        tool_indexes = {ix["name"] for ix in insp.get_indexes("tool_definitions")}
        assert "ix_tool_definitions_name_version" in tool_indexes

        rule_columns = {c["name"]: c for c in insp.get_columns("policy_rules")}
        assert set(rule_columns) == {
            "id",
            "rule_version",
            "tool_name",
            "tool_version",
            "effect",
            "conditions",
            "priority",
            "enabled",
            "created_at",
            "created_by",
        }
        assert rule_columns["tool_version"]["nullable"] is True
        rule_checks = {ck["name"]: ck for ck in insp.get_check_constraints("policy_rules")}
        assert "ck_policy_rules_effect" in rule_checks
        assert "require_approval" in rule_checks["ck_policy_rules_effect"]["sqltext"]
        rule_indexes = {ix["name"] for ix in insp.get_indexes("policy_rules")}
        assert "ix_policy_rules_tool_enabled_priority" in rule_indexes

        # Existing M3/M1 tables survive the M4 migration.
        assert {"runs", "run_events", "schedules"} <= tables

        engine.dispose()
        command.downgrade(cfg, BASE_REVISION)
        insp = inspect(engine)
        downgraded = set(insp.get_table_names())
        assert "mcp_servers" not in downgraded
        assert "tool_definitions" not in downgraded
        assert "policy_rules" not in downgraded
        assert {"runs", "run_events", "schedules"} <= downgraded

        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert {"mcp_servers", "tool_definitions", "policy_rules"} <= set(
            insp.get_table_names()
        )
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "TRUNCATE TABLE policy_rules, tool_definitions, mcp_servers "
                        "RESTART IDENTITY CASCADE"
                    )
                )
            engine.dispose()


def test_tool_definition_unique_version_and_policy_effect_check():
    cfg = _config()
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        command.upgrade(cfg, "head")
        with engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE policy_rules, tool_definitions, mcp_servers "
                    "RESTART IDENTITY CASCADE"
                )
            )
        now = datetime(2026, 1, 1, tzinfo=UTC)
        server_id = str(uuid.uuid4())
        with Session() as session:
            session.add(
                McpServerRow(
                    id=server_id,
                    name="policy-tools",
                    transport="stdio",
                    endpoint="python -m policy_tools",
                    version="1.0.0",
                    env_refs=["POLICY_DB_URL"],
                    description="fixture",
                    health="unknown",
                    health_checked_at=None,
                    created_at=now,
                )
            )
            session.commit()

        # Duplicate name is rejected.
        with Session() as session:
            session.add(
                McpServerRow(
                    id=str(uuid.uuid4()),
                    name="policy-tools",
                    transport="stdio",
                    endpoint="other",
                    version="2.0.0",
                    env_refs=[],
                    description=None,
                    health="unknown",
                    health_checked_at=None,
                    created_at=now,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()

        tool_id = str(uuid.uuid4())
        with Session() as session:
            session.add(
                ToolDefinitionRow(
                    id=tool_id,
                    server_id=server_id,
                    name="search_policy",
                    version="1.0.0",
                    input_schema={"type": "object"},
                    output_schema={"type": "object"},
                    schema_hash="a" * 64,
                    risk_class="read_only",
                    created_at=now,
                )
            )
            session.commit()

        with Session() as session:
            session.add(
                ToolDefinitionRow(
                    id=str(uuid.uuid4()),
                    server_id=server_id,
                    name="search_policy",
                    version="1.0.0",
                    input_schema={"type": "object"},
                    output_schema={"type": "object"},
                    schema_hash="b" * 64,
                    risk_class="read_only",
                    created_at=now,
                )
            )
            with pytest.raises(IntegrityError):
                session.commit()

        with Session() as session:
            session.add(
                ToolDefinitionRow(
                    id=str(uuid.uuid4()),
                    server_id=server_id,
                    name="search_policy",
                    version="1.1.0",
                    input_schema={"type": "object"},
                    output_schema={"type": "object"},
                    schema_hash="c" * 64,
                    risk_class="read_only",
                    created_at=now,
                )
            )
            session.commit()

        policy_id = str(uuid.uuid4())
        with Session() as session:
            session.add(
                PolicyRuleRow(
                    id=policy_id,
                    rule_version=1,
                    tool_name="search_policy",
                    tool_version="1.0.0",
                    effect="allow",
                    conditions={},
                    priority=100,
                    enabled=True,
                    created_at=now,
                    created_by="admin",
                )
            )
            session.commit()

        for bad_effect in ("permit", "ALLOW", ""):
            with Session() as session:
                session.add(
                    PolicyRuleRow(
                        id=str(uuid.uuid4()),
                        rule_version=2,
                        tool_name="search_policy",
                        tool_version=None,
                        effect=bad_effect,
                        conditions={},
                        priority=10,
                        enabled=True,
                        created_at=now,
                        created_by="admin",
                    )
                )
                with pytest.raises(IntegrityError):
                    session.commit()

        with engine.connect() as conn:
            count = conn.execute(
                text("SELECT count(*) FROM tool_definitions WHERE server_id = :sid"),
                {"sid": server_id},
            ).scalar_one()
            assert count == 2
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "TRUNCATE TABLE policy_rules, tool_definitions, mcp_servers "
                        "RESTART IDENTITY CASCADE"
                    )
                )
            engine.dispose()
