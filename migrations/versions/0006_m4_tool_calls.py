"""M4-T05 gateway tool call and audit tables.

Adds `tool_calls` (unique per run/attempt/step for replay protection, args hash/summary, policy
rule id, status/reason fields, latency/output summary, audit id) and `audit_events` (sanitised
actor/run/attempt/tool/version/decision/reason rows) from docs/design/004 5.3.

Revision ID: 0006_m4_tool_calls
Revises: 0005_m4_registry
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006_m4_tool_calls"
down_revision: str | None = "0005_m4_registry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "tool_calls",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("attempt_token", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("step", sa.Integer(), nullable=False),
        sa.Column("tool_name", sa.String(length=100), nullable=False),
        sa.Column("tool_version", sa.String(length=64), nullable=False),
        sa.Column("args_hash", sa.String(length=64), nullable=False),
        sa.Column("args_summary", JSON_TYPE, nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("policy_rule_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("output_bytes", sa.Integer(), nullable=True),
        sa.Column("result_summary", JSON_TYPE, nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("audit_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.UniqueConstraint(
            "run_id", "attempt_token", "step", name="uq_tool_calls_run_attempt_step"
        ),
        sa.CheckConstraint(
            "status IN ('requested','awaiting_approval','denied','running','succeeded',"
            "'failed','timeout','denied_by_policy','budget_exceeded')",
            name="ck_tool_calls_status",
        ),
    )
    op.create_foreign_key(
        "fk_tool_calls_run_id_runs",
        "tool_calls",
        "runs",
        ["run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_tool_calls_policy_rule_id_policy_rules",
        "tool_calls",
        "policy_rules",
        ["policy_rule_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_tool_calls_run_id", "tool_calls", ["run_id"], unique=False)

    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.String(length=128), nullable=False),
        sa.Column("run_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("attempt_token", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("tool_name", sa.String(length=100), nullable=True),
        sa.Column("tool_version", sa.String(length=64), nullable=True),
        sa.Column("decision", sa.String(length=32), nullable=True),
        sa.Column("reason_code", sa.String(length=64), nullable=True),
        sa.Column("approval_id", postgresql.UUID(as_uuid=False), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("meta", JSON_TYPE, nullable=False),
    )
    op.create_index(
        "ix_audit_events_run_ts", "audit_events", ["run_id", "ts"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_audit_events_run_ts", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_tool_calls_run_id", table_name="tool_calls")
    op.drop_constraint(
        "fk_tool_calls_policy_rule_id_policy_rules", "tool_calls", type_="foreignkey"
    )
    op.drop_constraint("fk_tool_calls_run_id_runs", "tool_calls", type_="foreignkey")
    op.drop_table("tool_calls")
