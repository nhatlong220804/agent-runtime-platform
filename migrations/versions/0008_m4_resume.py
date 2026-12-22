"""M4-T10 persisted run state for the approval resume step cursor.

Adds `runs.state` jsonb (default empty object): the gateway records the pending step cursor,
tool_call_id and approval_id when a call requires approval; the resume job claims the blocked
run with the same attempt_token and the driver re-enters at the saved `step_cursor`.

Revision ID: 0008_m4_resume
Revises: 0007_m4_approvals
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008_m4_resume"
down_revision: str | None = "0007_m4_approvals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column(
            "state",
            JSON_TYPE,
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.drop_column("runs", "state")
