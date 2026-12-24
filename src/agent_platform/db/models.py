"""SQLAlchemy 2 models for runs and run_events (PostgreSQL 16 in production)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JSONType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


class RunRow(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False)
    agent_version: Mapped[str] = mapped_column(String(64), nullable=False)
    trigger_type: Mapped[str] = mapped_column(String(16), nullable=False, default="api")
    trigger_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    schedule_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("schedules.id", name="fk_runs_schedule_id_schedules"),
        nullable=True,
    )
    attempt_token: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    agent_version_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "agent_versions.id",
            name="fk_runs_agent_version_id_agent_versions",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    trace_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    state: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    input: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("agent_name", "idempotency_key", name="uq_runs_agent_idempotency"),
        Index(
            "ux_runs_trigger_key",
            "trigger_key",
            unique=True,
            postgresql_where=text("trigger_key IS NOT NULL"),
        ),
        Index("ix_runs_created_at_id", "created_at", "id"),
        Index("ix_runs_status", "status"),
        Index("ix_runs_status_lease_expires", "status", "lease_expires_at"),
        Index("ix_runs_agent_created", "agent_name", "created_at", "id"),
    )


class ScheduleRow(Base):
    __tablename__ = "schedules"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False)
    agent_version: Mapped[str] = mapped_column(String(64), nullable=False)
    cron_expr: Mapped[str] = mapped_column(String(64), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    input: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_slot_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_schedules_enabled_next_run_at", "enabled", "next_run_at"),
    )


class McpServerRow(Base):
    __tablename__ = "mcp_servers"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    transport: Mapped[str] = mapped_column(String(32), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(1024), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    env_refs: Mapped[list[str]] = mapped_column(JSONType, nullable=False)
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    health: Mapped[str] = mapped_column(String(16), nullable=False, default="unknown")
    health_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (UniqueConstraint("name", name="uq_mcp_servers_name"),)


class ToolDefinitionRow(Base):
    __tablename__ = "tool_definitions"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    server_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "mcp_servers.id",
            name="fk_tool_definitions_server_id_mcp_servers",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    input_schema: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    output_schema: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    schema_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_class: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "server_id",
            "name",
            "version",
            name="uq_tool_definitions_server_name_version",
        ),
        Index("ix_tool_definitions_name_version", "name", "version"),
    )


class PolicyRuleRow(Base):
    __tablename__ = "policy_rules"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    rule_version: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(100), nullable=False)
    tool_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    effect: Mapped[str] = mapped_column(String(32), nullable=False)
    conditions: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "effect IN ('allow', 'deny', 'require_approval')",
            name="ck_policy_rules_effect",
        ),
        Index(
            "ix_policy_rules_tool_enabled_priority",
            "tool_name",
            "tool_version",
            "enabled",
            "priority",
        ),
    )


class ToolCallRow(Base):
    __tablename__ = "tool_calls"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("runs.id", name="fk_tool_calls_run_id_runs", ondelete="CASCADE"),
        nullable=False,
    )
    attempt_token: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    step: Mapped[int] = mapped_column(Integer, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(100), nullable=False)
    tool_version: Mapped[str] = mapped_column(String(64), nullable=False)
    args_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    args_summary: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    policy_rule_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "policy_rules.id",
            name="fk_tool_calls_policy_rule_id_policy_rules",
            ondelete="SET NULL",
        ),
        nullable=True,
    )
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    audit_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "approvals.id",
            name="fk_tool_calls_approval_id_approvals",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "run_id", "attempt_token", "step", name="uq_tool_calls_run_attempt_step"
        ),
        CheckConstraint(
            "status IN ('requested','awaiting_approval','denied','running','succeeded',"
            "'failed','timeout','denied_by_policy','budget_exceeded')",
            name="ck_tool_calls_status",
        ),
        Index("ix_tool_calls_run_id", "run_id"),
    )


class RunBudgetRow(Base):
    __tablename__ = "run_budgets"

    run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("runs.id", name="fk_run_budgets_run_id_runs", ondelete="CASCADE"),
        primary_key=True,
    )
    tokens_in_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_out_limit: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_limit_usd: Mapped[Any] = mapped_column(Numeric(12, 6), nullable=False)
    tokens_in_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tokens_out_used: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_used_usd: Mapped[Any] = mapped_column(
        Numeric(12, 6), nullable=False, default=0
    )
    overruns: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    __table_args__ = (
        CheckConstraint(
            "tokens_in_limit >= 0 AND tokens_out_limit >= 0 AND cost_limit_usd >= 0",
            name="ck_run_budgets_limits_nonnegative",
        ),
        CheckConstraint(
            "tokens_in_used >= 0 AND tokens_out_used >= 0 AND cost_used_usd >= 0 "
            "AND overruns >= 0",
            name="ck_run_budgets_usage_nonnegative",
        ),
    )


class ModelCallRow(Base):
    __tablename__ = "model_calls"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("runs.id", name="fk_model_calls_run_id_runs", ondelete="CASCADE"),
        nullable=False,
    )
    attempt_token: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    provider: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    pricing_version: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_usd: Mapped[Any] = mapped_column(Numeric(12, 6), nullable=True)
    tokens_unknown: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        Index("ix_model_calls_run_created", "run_id", "created_at"),
    )


class ApprovalRow(Base):
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    tool_call_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "tool_calls.id",
            name="fk_approvals_tool_call_id_tool_calls",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("runs.id", name="fk_approvals_run_id_runs", ondelete="CASCADE"),
        nullable=False,
    )
    attempt_token: Mapped[str] = mapped_column(Uuid(as_uuid=False), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    decision: Mapped[str | None] = mapped_column(String(16), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    used_by_tool_call_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "tool_calls.id",
            name="fk_approvals_used_by_tool_call_id_tool_calls",
            ondelete="SET NULL",
        ),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint("tool_call_id", name="uq_approvals_tool_call_id"),
        CheckConstraint(
            "status IN ('pending','approved','denied','expired','stale')",
            name="ck_approvals_status",
        ),
        CheckConstraint(
            "decision IS NULL OR decision IN ('approve','deny')",
            name="ck_approvals_decision",
        ),
        Index("ix_approvals_status_expires_at", "status", "expires_at"),
        Index("ix_approvals_run_id", "run_id"),
    )


class AuditEventRow(Base):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor: Mapped[str] = mapped_column(String(128), nullable=False)
    run_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), nullable=True)
    attempt_token: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), nullable=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tool_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)

    __table_args__ = (Index("ix_audit_events_run_ts", "run_id", "ts"),)


class AgentRow(Base):
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (UniqueConstraint("name", name="uq_agents_name"),)


class AgentVersionRow(Base):
    __tablename__ = "agent_versions"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    agent_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "agents.id", name="fk_agent_versions_agent_id_agents", ondelete="CASCADE"
        ),
        nullable=False,
    )
    version: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    prompt_ref: Mapped[str] = mapped_column(Text, nullable=False)
    tools: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "agent_id", "version", name="uq_agent_versions_agent_version"
        ),
        Index("ix_agent_versions_config_hash", "config_hash"),
    )


class FixtureSetRow(Base):
    __tablename__ = "fixture_sets"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    source: Mapped[str] = mapped_column(String(100), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False)
    hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_fixture_sets_name", "name"),)


class FixtureRow(Base):
    __tablename__ = "fixtures"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    set_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "fixture_sets.id",
            name="fk_fixtures_set_id_fixture_sets",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("set_id", "name", name="uq_fixtures_set_name"),
    )


class DiffJobRow(Base):
    __tablename__ = "diff_jobs"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    base_version_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "agent_versions.id",
            name="fk_diff_jobs_base_version_id_agent_versions",
        ),
        nullable=False,
    )
    candidate_version_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey(
            "agent_versions.id",
            name="fk_diff_jobs_candidate_version_id_agent_versions",
        ),
        nullable=False,
    )
    fixture_set_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("fixture_sets.id", name="fk_diff_jobs_fixture_set_id_fixture_sets"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False)
    summary: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    provenance: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed')",
            name="ck_diff_jobs_status",
        ),
        Index("ix_diff_jobs_status_created_at", "status", "created_at"),
        Index("ix_diff_jobs_fixture_set_id", "fixture_set_id"),
    )


class DiffItemRow(Base):
    __tablename__ = "diff_items"

    id: Mapped[str] = mapped_column(Uuid(as_uuid=False), primary_key=True)
    diff_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("diff_jobs.id", name="fk_diff_items_diff_id_diff_jobs", ondelete="CASCADE"),
        nullable=False,
    )
    fixture_id: Mapped[str] = mapped_column(
        Uuid(as_uuid=False),
        ForeignKey("fixtures.id", name="fk_diff_items_fixture_id_fixtures"),
        nullable=False,
    )
    base_run_id: Mapped[str | None] = mapped_column(Uuid(as_uuid=False), nullable=True)
    candidate_run_id: Mapped[str | None] = mapped_column(
        Uuid(as_uuid=False), nullable=True
    )
    outcome_base: Mapped[str | None] = mapped_column(String(16), nullable=True)
    outcome_candidate: Mapped[str | None] = mapped_column(String(16), nullable=True)
    latency_base_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_candidate_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cost_base: Mapped[Any] = mapped_column(Numeric(12, 6), nullable=True)
    cost_candidate: Mapped[Any] = mapped_column(Numeric(12, 6), nullable=True)
    tokens_base: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    tokens_candidate: Mapped[dict[str, Any] | None] = mapped_column(
        JSONType, nullable=True
    )
    flags: Mapped[list[str]] = mapped_column(JSONType, nullable=False)
    explanation_codes: Mapped[list[str]] = mapped_column(JSONType, nullable=False)
    excluded_side: Mapped[str | None] = mapped_column(String(16), nullable=True)
    exclusion_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "diff_id", "fixture_id", name="uq_diff_items_diff_fixture"
        ),
        Index("ix_diff_items_fixture_id", "fixture_id"),
    )


class RunEventRow(Base):
    __tablename__ = "run_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("runs.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    attempt: Mapped[int | None] = mapped_column(Integer, nullable=True)
    code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_run_events_run_seq"),
        Index("ix_run_events_run_seq", "run_id", "seq"),
    )
