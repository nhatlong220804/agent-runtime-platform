"""M4-T11 run budgets and model call accounting tables.

Adds `run_budgets` (per-run token/cost limits + usage + overrun counter) and `model_calls`
(per-call provider/model/pricing_version/token/cost/outcome rows with nullable tokens/cost when
`tokens_unknown` is true) from docs/design/004 5.3.

Revision ID: 0009_m4_budgets
Revises: 0008_m4_resume
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009_m4_budgets"
down_revision: str | None = "0008_m4_resume"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "run_budgets",
        sa.Column("run_id", sa.String(length=36), primary_key=True),
        sa.Column("tokens_in_limit", sa.Integer(), nullable=False),
        sa.Column("tokens_out_limit", sa.Integer(), nullable=False),
        sa.Column("cost_limit_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("tokens_in_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tokens_out_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_used_usd", sa.Numeric(12, 6), nullable=False, server_default="0"),
        sa.Column("overruns", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint(
            "tokens_in_limit >= 0 AND tokens_out_limit >= 0 AND cost_limit_usd >= 0",
            name="ck_run_budgets_limits_nonnegative",
        ),
        sa.CheckConstraint(
            "tokens_in_used >= 0 AND tokens_out_used >= 0 AND cost_used_usd >= 0 "
            "AND overruns >= 0",
            name="ck_run_budgets_usage_nonnegative",
        ),
    )
    op.create_foreign_key(
        "fk_run_budgets_run_id_runs",
        "run_budgets",
        "runs",
        ["run_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.create_table(
        "model_calls",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("attempt_token", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("provider", sa.String(length=100), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("pricing_version", sa.String(length=64), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column(
            "tokens_unknown", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_foreign_key(
        "fk_model_calls_run_id_runs",
        "model_calls",
        "runs",
        ["run_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_model_calls_run_created",
        "model_calls",
        ["run_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_model_calls_run_created", table_name="model_calls")
    op.drop_constraint(
        "fk_model_calls_run_id_runs", "model_calls", type_="foreignkey"
    )
    op.drop_table("model_calls")
    op.drop_constraint(
        "fk_run_budgets_run_id_runs", "run_budgets", type_="foreignkey"
    )
    op.drop_table("run_budgets")
