"""M3-T10 trace correlation column.

Revision ID: 0004_m3_trace
Revises: 0003_m3_leases
Create Date: 2026-12-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_m3_trace"
down_revision: str | None = "0003_m3_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("runs", sa.Column("trace_id", sa.String(length=32), nullable=True))


def downgrade() -> None:
    op.drop_column("runs", "trace_id")
