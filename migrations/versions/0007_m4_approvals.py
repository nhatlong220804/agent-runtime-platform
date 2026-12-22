"""M4-T08 approval rows and tool-call approval link.

Adds `approvals` from docs/design/004 5.3/5.5: one approval per tool call
(`tool_call_id` unique), run/attempt binding, decision fields, expiry, status check
(pending/approved/denied/expired/stale), and the one-time `used_at` /
`used_by_tool_call_id` guard. Adds `tool_calls.approval_id` so the call records the
approval that gates it.

Revision ID: 0007_m4_approvals
Revises: 0006_m4_tool_calls
Create Date: 2026-12-22
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007_m4_approvals"
down_revision: str | None = "0006_m4_tool_calls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "approvals",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("tool_call_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("attempt_token", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=True),
        sa.Column("decided_by", sa.String(length=128), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "used_by_tool_call_id", postgresql.UUID(as_uuid=False), nullable=True
        ),
        sa.UniqueConstraint("tool_call_id", name="uq_approvals_tool_call_id"),
        sa.CheckConstraint(
            "status IN ('pending','approved','denied','expired','stale')",
            name="ck_approvals_status",
        ),
        sa.CheckConstraint(
            "decision IS NULL OR decision IN ('approve','deny')",
            name="ck_approvals_decision",
        ),
    )
    op.create_foreign_key(
        "fk_approvals_tool_call_id_tool_calls",
        "approvals",
        "tool_calls",
        ["tool_call_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_approvals_run_id_runs",
        "approvals",
        "runs",
        ["run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_approvals_used_by_tool_call_id_tool_calls",
        "approvals",
        "tool_calls",
        ["used_by_tool_call_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_approvals_status_expires_at",
        "approvals",
        ["status", "expires_at"],
        unique=False,
    )
    op.create_index("ix_approvals_run_id", "approvals", ["run_id"], unique=False)

    op.add_column(
        "tool_calls",
        sa.Column("approval_id", postgresql.UUID(as_uuid=False), nullable=True),
    )
    op.create_foreign_key(
        "fk_tool_calls_approval_id_approvals",
        "tool_calls",
        "approvals",
        ["approval_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_tool_calls_approval_id_approvals", "tool_calls", type_="foreignkey"
    )
    op.drop_column("tool_calls", "approval_id")
    op.drop_index("ix_approvals_run_id", table_name="approvals")
    op.drop_index("ix_approvals_status_expires_at", table_name="approvals")
    op.drop_constraint(
        "fk_approvals_used_by_tool_call_id_tool_calls", "approvals", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_approvals_run_id_runs", "approvals", type_="foreignkey"
    )
    op.drop_constraint(
        "fk_approvals_tool_call_id_tool_calls", "approvals", type_="foreignkey"
    )
    op.drop_table("approvals")
