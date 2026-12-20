"""M3-T01 trigger identity columns and schedules table.

Adds `runs.trigger_key` (unique partial index for non-null values), `runs.schedule_id` (FK to
`schedules`), and the `schedules` table from docs/design/003 §5.3. `runs.trigger_type` already
exists from M1 with nullable=False default 'api'.

Revision ID: 0002_m3_triggers
Revises: 0001_initial
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_m3_triggers"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "schedules",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("agent_name", sa.String(length=100), nullable=False),
        sa.Column("agent_version", sa.String(length=64), nullable=False),
        sa.Column("cron_expr", sa.String(length=64), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("input", JSON_TYPE, nullable=False),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False),
        sa.Column("max_attempts", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_slot_utc", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_schedules_enabled_next_run_at",
        "schedules",
        ["enabled", "next_run_at"],
        unique=False,
    )

    op.add_column("runs", sa.Column("trigger_key", sa.String(length=128), nullable=True))
    op.create_index(
        "ux_runs_trigger_key",
        "runs",
        ["trigger_key"],
        unique=True,
        postgresql_where=sa.text("trigger_key IS NOT NULL"),
    )
    op.add_column(
        "runs", sa.Column("schedule_id", postgresql.UUID(as_uuid=False), nullable=True)
    )
    op.create_foreign_key(
        "fk_runs_schedule_id_schedules",
        "runs",
        "schedules",
        ["schedule_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_runs_schedule_id_schedules", "runs", type_="foreignkey")
    op.drop_column("runs", "schedule_id")
    op.drop_index("ux_runs_trigger_key", table_name="runs")
    op.drop_column("runs", "trigger_key")
    op.drop_index("ix_schedules_enabled_next_run_at", table_name="schedules")
    op.drop_table("schedules")
