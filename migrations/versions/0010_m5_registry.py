"""M5-T01 initial M5 tables: agents, versions, fixtures and diffs.

Adds `agents`, immutable `agent_versions`, `fixture_sets`, `fixtures`, `diff_jobs`,
`diff_items` and nullable `runs.agent_version_id` from docs/design/005 5.3. PostgreSQL gets
a BEFORE UPDATE OR DELETE trigger on `agent_versions` so history cannot be rewritten.

Revision ID: 0010_m5_registry
Revises: 0009_m4_budgets
Create Date: 2026-12-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010_m5_registry"
down_revision: str | None = "0009_m4_budgets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
UUID_TYPE = postgresql.UUID(as_uuid=False)


def _is_postgresql() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    op.create_table(
        "agents",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", name="uq_agents_name"),
    )
    op.create_table(
        "agent_versions",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("agent_id", UUID_TYPE, nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("prompt_ref", sa.Text(), nullable=False),
        sa.Column("tools", JSON_TYPE, nullable=False, server_default=sa.text("'[]'")),
        sa.Column("settings", JSON_TYPE, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "agent_id", "version", name="uq_agent_versions_agent_version"
        ),
    )
    op.create_foreign_key(
        "fk_agent_versions_agent_id_agents",
        "agent_versions",
        "agents",
        ["agent_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_agent_versions_config_hash",
        "agent_versions",
        ["config_hash"],
        unique=False,
    )

    op.create_table(
        "fixture_sets",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column("hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_fixture_sets_name", "fixture_sets", ["name"], unique=False)

    op.create_table(
        "fixtures",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("set_id", UUID_TYPE, nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("payload", JSON_TYPE, nullable=False),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.UniqueConstraint("set_id", "name", name="uq_fixtures_set_name"),
    )
    op.create_foreign_key(
        "fk_fixtures_set_id_fixture_sets",
        "fixtures",
        "fixture_sets",
        ["set_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.create_table(
        "diff_jobs",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("base_version_id", UUID_TYPE, nullable=False),
        sa.Column("candidate_version_id", UUID_TYPE, nullable=False),
        sa.Column("fixture_set_id", UUID_TYPE, nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("settings", JSON_TYPE, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("summary", JSON_TYPE, nullable=True),
        sa.Column("provenance", JSON_TYPE, nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed')",
            name="ck_diff_jobs_status",
        ),
    )
    op.create_foreign_key(
        "fk_diff_jobs_base_version_id_agent_versions",
        "diff_jobs",
        "agent_versions",
        ["base_version_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_diff_jobs_candidate_version_id_agent_versions",
        "diff_jobs",
        "agent_versions",
        ["candidate_version_id"],
        ["id"],
    )
    op.create_foreign_key(
        "fk_diff_jobs_fixture_set_id_fixture_sets",
        "diff_jobs",
        "fixture_sets",
        ["fixture_set_id"],
        ["id"],
    )
    op.create_index(
        "ix_diff_jobs_status_created_at",
        "diff_jobs",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_diff_jobs_fixture_set_id",
        "diff_jobs",
        ["fixture_set_id"],
        unique=False,
    )

    op.create_table(
        "diff_items",
        sa.Column("id", UUID_TYPE, primary_key=True),
        sa.Column("diff_id", UUID_TYPE, nullable=False),
        sa.Column("fixture_id", UUID_TYPE, nullable=False),
        sa.Column("base_run_id", UUID_TYPE, nullable=True),
        sa.Column("candidate_run_id", UUID_TYPE, nullable=True),
        sa.Column("outcome_base", sa.String(length=16), nullable=True),
        sa.Column("outcome_candidate", sa.String(length=16), nullable=True),
        sa.Column("latency_base_ms", sa.Integer(), nullable=True),
        sa.Column("latency_candidate_ms", sa.Integer(), nullable=True),
        sa.Column("cost_base", sa.Numeric(12, 6), nullable=True),
        sa.Column("cost_candidate", sa.Numeric(12, 6), nullable=True),
        sa.Column("tokens_base", JSON_TYPE, nullable=True),
        sa.Column("tokens_candidate", JSON_TYPE, nullable=True),
        sa.Column("flags", JSON_TYPE, nullable=False, server_default=sa.text("'[]'")),
        sa.Column(
            "explanation_codes",
            JSON_TYPE,
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("excluded_side", sa.String(length=16), nullable=True),
        sa.Column("exclusion_reason", sa.String(length=64), nullable=True),
        sa.UniqueConstraint(
            "diff_id", "fixture_id", name="uq_diff_items_diff_fixture"
        ),
    )
    op.create_foreign_key(
        "fk_diff_items_diff_id_diff_jobs",
        "diff_items",
        "diff_jobs",
        ["diff_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_diff_items_fixture_id_fixtures",
        "diff_items",
        "fixtures",
        ["fixture_id"],
        ["id"],
    )
    op.create_index(
        "ix_diff_items_fixture_id", "diff_items", ["fixture_id"], unique=False
    )

    op.add_column(
        "runs", sa.Column("agent_version_id", UUID_TYPE, nullable=True)
    )
    op.create_foreign_key(
        "fk_runs_agent_version_id_agent_versions",
        "runs",
        "agent_versions",
        ["agent_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_runs_agent_version_id", "runs", ["agent_version_id"], unique=False
    )

    if _is_postgresql():
        op.execute(
            """
            CREATE OR REPLACE FUNCTION prevent_agent_version_mutation()
            RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'agent_versions rows are immutable'
                    USING ERRCODE = '23514';
            END;
            $$;
            """
        )
        op.execute(
            """
            CREATE TRIGGER trg_agent_versions_immutable
            BEFORE UPDATE OR DELETE ON agent_versions
            FOR EACH ROW EXECUTE FUNCTION prevent_agent_version_mutation();
            """
        )


def downgrade() -> None:
    if _is_postgresql():
        op.execute(
            "DROP TRIGGER IF EXISTS trg_agent_versions_immutable "
            "ON agent_versions"
        )
        op.execute("DROP FUNCTION IF EXISTS prevent_agent_version_mutation()")

    op.drop_index("ix_runs_agent_version_id", table_name="runs")
    op.drop_constraint(
        "fk_runs_agent_version_id_agent_versions", "runs", type_="foreignkey"
    )
    op.drop_column("runs", "agent_version_id")

    op.drop_index("ix_diff_items_fixture_id", table_name="diff_items")
    op.drop_table("diff_items")
    op.drop_index("ix_diff_jobs_fixture_set_id", table_name="diff_jobs")
    op.drop_index("ix_diff_jobs_status_created_at", table_name="diff_jobs")
    op.drop_table("diff_jobs")
    op.drop_table("fixtures")
    op.drop_index("ix_fixture_sets_name", table_name="fixture_sets")
    op.drop_table("fixture_sets")
    op.drop_index("ix_agent_versions_config_hash", table_name="agent_versions")
    op.drop_table("agent_versions")
    op.drop_table("agents")
