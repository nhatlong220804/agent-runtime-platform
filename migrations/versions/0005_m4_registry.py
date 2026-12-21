"""M4-T02 registry and policy tables.

Adds `mcp_servers`, `tool_definitions` and `policy_rules` from docs/design/004 5.3:
unique tool definition per `(server_id, name, version)`, schema hash and risk class, and policy
rules with the allow/deny/require_approval effect check.

Revision ID: 0005_m4_registry
Revises: 0004_m3_trace
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_m4_registry"
down_revision: str | None = "0004_m3_trace"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON_TYPE = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "mcp_servers",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("transport", sa.String(length=32), nullable=False),
        sa.Column("endpoint", sa.String(length=1024), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("env_refs", JSON_TYPE, nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("health", sa.String(length=16), nullable=False),
        sa.Column("health_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name", name="uq_mcp_servers_name"),
    )

    op.create_table(
        "tool_definitions",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("server_id", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("version", sa.String(length=64), nullable=False),
        sa.Column("input_schema", JSON_TYPE, nullable=False),
        sa.Column("output_schema", JSON_TYPE, nullable=False),
        sa.Column("schema_hash", sa.String(length=64), nullable=False),
        sa.Column("risk_class", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "server_id",
            "name",
            "version",
            name="uq_tool_definitions_server_name_version",
        ),
    )
    op.create_foreign_key(
        "fk_tool_definitions_server_id_mcp_servers",
        "tool_definitions",
        "mcp_servers",
        ["server_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_tool_definitions_name_version",
        "tool_definitions",
        ["name", "version"],
        unique=False,
    )

    op.create_table(
        "policy_rules",
        sa.Column("id", postgresql.UUID(as_uuid=False), primary_key=True),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("tool_name", sa.String(length=100), nullable=False),
        sa.Column("tool_version", sa.String(length=64), nullable=True),
        sa.Column("effect", sa.String(length=32), nullable=False),
        sa.Column("conditions", JSON_TYPE, nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(length=128), nullable=False),
        sa.CheckConstraint(
            "effect IN ('allow', 'deny', 'require_approval')",
            name="ck_policy_rules_effect",
        ),
    )
    op.create_index(
        "ix_policy_rules_tool_enabled_priority",
        "policy_rules",
        ["tool_name", "tool_version", "enabled", "priority"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_policy_rules_tool_enabled_priority", table_name="policy_rules"
    )
    op.drop_table("policy_rules")
    op.drop_index(
        "ix_tool_definitions_name_version", table_name="tool_definitions"
    )
    op.drop_constraint(
        "fk_tool_definitions_server_id_mcp_servers",
        "tool_definitions",
        type_="foreignkey",
    )
    op.drop_table("tool_definitions")
    op.drop_table("mcp_servers")
