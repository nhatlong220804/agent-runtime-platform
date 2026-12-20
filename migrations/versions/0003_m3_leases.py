"""M3-T07 lease columns for per-attempt token fencing.

Revision ID: 0003_m3_leases
Revises: 0002_m3_triggers
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_m3_leases"
down_revision: str | None = "0002_m3_triggers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column("attempt_token", postgresql.UUID(as_uuid=False), nullable=True),
    )
    op.add_column("runs", sa.Column("lease_owner", sa.String(length=128), nullable=True))
    op.add_column(
        "runs",
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_runs_status_lease_expires",
        "runs",
        ["status", "lease_expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_runs_status_lease_expires", table_name="runs")
    op.drop_column("runs", "lease_expires_at")
    op.drop_column("runs", "lease_owner")
    op.drop_column("runs", "attempt_token")
