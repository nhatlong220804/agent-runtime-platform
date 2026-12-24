"""SQL repository (PostgreSQL 16) with guarded, version-checked transitions."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import case, create_engine, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..diff.contracts import DiffItem, DiffJob
from ..domain.errors import (
    AgentVersionConflict,
    ApprovalExists,
    BudgetExists,
    IdempotencyKeyExists,
    McpServerNameExists,
    PolicyRuleNotFound,
    ToolCallExists,
    ToolDefinitionExists,
    TriggerKeyExists,
)
from ..domain.models import Run, RunEvent, Schedule
from ..domain.status import RunStatus
from ..fixtures.contracts import Fixture, FixtureSet
from ..mcp.contracts import AuditEvent, McpServer, ToolCall, ToolDefinition
from ..model.contracts import ModelCall, RunBudget
from ..policy.approvals import Approval
from ..policy.contracts import PolicyRule
from ..versions.contracts import Agent, AgentVersion
from .models import (
    AgentRow,
    AgentVersionRow,
    ApprovalRow,
    AuditEventRow,
    DiffItemRow,
    DiffJobRow,
    FixtureRow,
    FixtureSetRow,
    McpServerRow,
    ModelCallRow,
    PolicyRuleRow,
    RunBudgetRow,
    RunEventRow,
    RunRow,
    ScheduleRow,
    ToolCallRow,
    ToolDefinitionRow,
)


def make_engine(database_url: str):
    return create_engine(database_url, pool_pre_ping=True, future=True)


def make_session_factory(engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


def row_to_run(row: RunRow) -> Run:
    return Run(
        id=row.id,
        agent_name=row.agent_name,
        agent_version=row.agent_version,
        trigger_type=row.trigger_type,
        input=row.input or {},
        request_hash=row.request_hash,
        idempotency_key=row.idempotency_key,
        status=RunStatus(row.status),
        attempt=row.attempt,
        max_attempts=row.max_attempts,
        timeout_seconds=row.timeout_seconds,
        available_at=row.available_at,
        cancel_requested=row.cancel_requested,
        started_at=row.started_at,
        finished_at=row.finished_at,
        heartbeat_at=row.heartbeat_at,
        deadline_at=row.deadline_at,
        row_version=row.row_version,
        output=row.output,
        error_code=row.error_code,
        error_message=row.error_message,
        created_at=row.created_at,
        updated_at=row.updated_at,
        trigger_key=row.trigger_key,
        schedule_id=row.schedule_id,
        attempt_token=row.attempt_token,
        lease_owner=row.lease_owner,
        lease_expires_at=row.lease_expires_at,
        trace_id=row.trace_id,
        state=row.state or {},
        agent_version_id=row.agent_version_id,
    )


def row_to_agent(row: AgentRow) -> Agent:
    return Agent(id=row.id, name=row.name, created_at=row.created_at)


def row_to_agent_version(row: AgentVersionRow, agent_name: str) -> AgentVersion:
    return AgentVersion(
        id=row.id,
        agent_id=row.agent_id,
        agent_name=agent_name,
        version=row.version,
        model=row.model,
        prompt_ref=row.prompt_ref,
        tools=list(row.tools or []),
        settings=dict(row.settings or {}),
        config_hash=row.config_hash,
        created_at=row.created_at,
    )


def row_to_fixture_set(row: FixtureSetRow) -> FixtureSet:
    return FixtureSet(
        id=row.id,
        name=row.name,
        source=row.source,
        item_count=row.item_count,
        hash=row.hash,
        created_at=row.created_at,
    )


def row_to_fixture(row: FixtureRow) -> Fixture:
    return Fixture(
        id=row.id,
        set_id=row.set_id,
        name=row.name,
        payload=dict(row.payload or {}),
        payload_hash=row.payload_hash,
    )


def row_to_diff_job(row: DiffJobRow) -> DiffJob:
    return DiffJob(
        id=row.id,
        base_version_id=row.base_version_id,
        candidate_version_id=row.candidate_version_id,
        fixture_set_id=row.fixture_set_id,
        status=row.status,
        settings=dict(row.settings or {}),
        summary=dict(row.summary) if row.summary is not None else None,
        provenance=dict(row.provenance) if row.provenance is not None else None,
        error_code=row.error_code,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


def row_to_diff_item(row: DiffItemRow) -> DiffItem:
    return DiffItem(
        id=row.id,
        diff_id=row.diff_id,
        fixture_id=row.fixture_id,
        base_run_id=row.base_run_id,
        candidate_run_id=row.candidate_run_id,
        outcome_base=row.outcome_base,
        outcome_candidate=row.outcome_candidate,
        latency_base_ms=row.latency_base_ms,
        latency_candidate_ms=row.latency_candidate_ms,
        cost_base=Decimal(row.cost_base) if row.cost_base is not None else None,
        cost_candidate=(
            Decimal(row.cost_candidate) if row.cost_candidate is not None else None
        ),
        tokens_base=dict(row.tokens_base) if row.tokens_base is not None else None,
        tokens_candidate=(
            dict(row.tokens_candidate) if row.tokens_candidate is not None else None
        ),
        flags=list(row.flags or []),
        explanation_codes=list(row.explanation_codes or []),
        excluded_side=row.excluded_side,
        exclusion_reason=row.exclusion_reason,
    )


def row_to_event(row: RunEventRow) -> RunEvent:
    return RunEvent(
        id=row.id,
        run_id=row.run_id,
        seq=row.seq,
        type=row.type,
        from_status=RunStatus(row.from_status) if row.from_status else None,
        to_status=RunStatus(row.to_status) if row.to_status else None,
        attempt=row.attempt,
        code=row.code,
        message=row.message,
        details=row.details or {},
        created_at=row.created_at,
    )


def row_to_schedule(row: ScheduleRow) -> Schedule:
    return Schedule(
        id=row.id,
        agent_name=row.agent_name,
        agent_version=row.agent_version,
        cron_expr=row.cron_expr,
        timezone=row.timezone,
        input=row.input or {},
        timeout_seconds=row.timeout_seconds,
        max_attempts=row.max_attempts,
        enabled=row.enabled,
        next_run_at=row.next_run_at,
        last_slot_utc=row.last_slot_utc,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def row_to_mcp_server(row: McpServerRow) -> McpServer:
    return McpServer(
        id=row.id,
        name=row.name,
        transport=row.transport,
        endpoint=row.endpoint,
        version=row.version,
        env_refs=list(row.env_refs or []),
        description=row.description,
        health=row.health,
        health_checked_at=row.health_checked_at,
        created_at=row.created_at,
    )


def row_to_tool_definition(row: ToolDefinitionRow) -> ToolDefinition:
    return ToolDefinition(
        id=row.id,
        server_id=row.server_id,
        name=row.name,
        version=row.version,
        input_schema=row.input_schema or {},
        output_schema=row.output_schema or {},
        schema_hash=row.schema_hash,
        risk_class=row.risk_class,
        created_at=row.created_at,
    )


def row_to_policy_rule(row: PolicyRuleRow) -> PolicyRule:
    return PolicyRule(
        id=row.id,
        rule_version=row.rule_version,
        tool_name=row.tool_name,
        tool_version=row.tool_version,
        effect=row.effect,
        conditions=row.conditions or {},
        priority=row.priority,
        enabled=row.enabled,
        created_at=row.created_at,
        created_by=row.created_by,
    )


def row_to_tool_call(row: ToolCallRow) -> ToolCall:
    return ToolCall(
        id=row.id,
        run_id=row.run_id,
        attempt_token=str(row.attempt_token),
        step=row.step,
        tool_name=row.tool_name,
        tool_version=row.tool_version,
        args_hash=row.args_hash,
        args_summary=row.args_summary or {},
        status=row.status,
        policy_rule_id=row.policy_rule_id,
        reason_code=row.reason_code,
        started_at=row.started_at,
        finished_at=row.finished_at,
        latency_ms=row.latency_ms,
        output_bytes=row.output_bytes,
        result_summary=row.result_summary,
        error_code=row.error_code,
        audit_id=row.audit_id,
        approval_id=row.approval_id,
    )


def row_to_run_budget(row: RunBudgetRow) -> RunBudget:
    return RunBudget(
        run_id=row.run_id,
        tokens_in_limit=row.tokens_in_limit,
        tokens_out_limit=row.tokens_out_limit,
        cost_limit_usd=Decimal(row.cost_limit_usd),
        tokens_in_used=row.tokens_in_used,
        tokens_out_used=row.tokens_out_used,
        cost_used_usd=Decimal(row.cost_used_usd),
        overruns=row.overruns,
    )


def row_to_model_call(row: ModelCallRow) -> ModelCall:
    return ModelCall(
        id=row.id,
        run_id=row.run_id,
        attempt_token=str(row.attempt_token),
        provider=row.provider,
        model=row.model,
        pricing_version=row.pricing_version,
        prompt_tokens=row.prompt_tokens,
        completion_tokens=row.completion_tokens,
        cost_usd=Decimal(row.cost_usd) if row.cost_usd is not None else None,
        tokens_unknown=row.tokens_unknown,
        outcome=row.outcome,
        created_at=row.created_at,
    )


def row_to_approval(row: ApprovalRow) -> Approval:
    return Approval(
        id=row.id,
        tool_call_id=row.tool_call_id,
        run_id=row.run_id,
        attempt_token=str(row.attempt_token),
        reason=row.reason,
        decision=row.decision,
        decided_by=row.decided_by,
        decision_reason=row.decision_reason,
        decided_at=row.decided_at,
        expires_at=row.expires_at,
        status=row.status,
        used_at=row.used_at,
        used_by_tool_call_id=row.used_by_tool_call_id,
    )


def row_to_audit_event(row: AuditEventRow) -> AuditEvent:
    return AuditEvent(
        id=row.id,
        ts=row.ts,
        actor=row.actor,
        run_id=str(row.run_id) if row.run_id is not None else None,
        attempt_token=str(row.attempt_token) if row.attempt_token is not None else None,
        action=row.action,
        tool_name=row.tool_name,
        tool_version=row.tool_version,
        decision=row.decision,
        reason_code=row.reason_code,
        approval_id=row.approval_id,
        latency_ms=row.latency_ms,
        meta=row.meta or {},
    )


RUN_FIELDS = (
    "id",
    "agent_name",
    "agent_version",
    "trigger_type",
    "trigger_key",
    "schedule_id",
    "attempt_token",
    "lease_owner",
    "lease_expires_at",
    "trace_id",
    "state",
    "agent_version_id",
    "input",
    "request_hash",
    "idempotency_key",
    "status",
    "attempt",
    "max_attempts",
    "timeout_seconds",
    "available_at",
    "cancel_requested",
    "started_at",
    "finished_at",
    "heartbeat_at",
    "deadline_at",
    "row_version",
    "output",
    "error_code",
    "error_message",
    "created_at",
    "updated_at",
)


def run_row_from_domain(run: Run) -> RunRow:
    row = RunRow(**{field: getattr(run, field) for field in RUN_FIELDS})
    row.status = str(run.status)
    return row


def event_row_from_domain(event: RunEvent, seq: int) -> RunEventRow:
    return RunEventRow(
        id=event.id,
        run_id=event.run_id,
        seq=seq,
        type=event.type,
        from_status=str(event.from_status) if event.from_status else None,
        to_status=str(event.to_status) if event.to_status else None,
        attempt=event.attempt,
        code=event.code,
        message=event.message,
        details=event.details or {},
        created_at=event.created_at,
    )


SCHEDULE_FIELDS = (
    "id",
    "agent_name",
    "agent_version",
    "cron_expr",
    "timezone",
    "input",
    "timeout_seconds",
    "max_attempts",
    "enabled",
    "next_run_at",
    "last_slot_utc",
    "created_at",
    "updated_at",
)


class SqlRepository:
    """PostgreSQL repository. Every method opens its own session/transaction."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._sf = session_factory

    # -- read -------------------------------------------------------------

    def ping(self) -> bool:
        try:
            with self._sf() as session:
                session.execute(text("SELECT 1"))
            return True
        except SQLAlchemyError:
            return False

    def get_run(self, run_id: str) -> Run | None:
        with self._sf() as session:
            row = session.get(RunRow, run_id)
            return row_to_run(row) if row is not None else None

    def find_by_idempotency(self, agent_name: str, idempotency_key: str) -> Run | None:
        with self._sf() as session:
            row = session.execute(
                select(RunRow).where(
                    RunRow.agent_name == agent_name, RunRow.idempotency_key == idempotency_key
                )
            ).scalar_one_or_none()
            return row_to_run(row) if row is not None else None

    def find_by_trigger_key(self, trigger_key: str) -> Run | None:
        with self._sf() as session:
            row = session.execute(
                select(RunRow).where(RunRow.trigger_key == trigger_key)
            ).scalar_one_or_none()
            return row_to_run(row) if row is not None else None

    def list_runs(
        self,
        *,
        status: str | None = None,
        agent_name: str | None = None,
        limit: int = 20,
        offset: int = 0,
        trigger_type: str | None = None,
    ) -> tuple[list[Run], int]:
        conditions = []
        if status is not None:
            conditions.append(RunRow.status == status)
        if agent_name is not None:
            conditions.append(RunRow.agent_name == agent_name)
        if trigger_type is not None:
            conditions.append(RunRow.trigger_type == trigger_type)
        with self._sf() as session:
            total = session.execute(
                select(func.count()).select_from(RunRow).where(*conditions)
            ).scalar_one()
            rows = (
                session.execute(
                    select(RunRow)
                    .where(*conditions)
                    .order_by(RunRow.created_at.desc(), RunRow.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
                .scalars()
                .all()
            )
            return [row_to_run(r) for r in rows], int(total)

    def list_events(
        self,
        run_id: str,
        limit: int = 20,
        offset: int = 0,
        after_seq: int | None = None,
    ) -> tuple[list[RunEvent], int]:
        conditions = [RunEventRow.run_id == run_id]
        if after_seq is not None:
            conditions.append(RunEventRow.seq > after_seq)
        with self._sf() as session:
            total = session.execute(
                select(func.count()).select_from(RunEventRow).where(*conditions)
            ).scalar_one()
            rows = (
                session.execute(
                    select(RunEventRow)
                    .where(*conditions)
                    .order_by(RunEventRow.seq.asc())
                    .limit(limit)
                    .offset(offset)
                )
                .scalars()
                .all()
            )
            return [row_to_event(r) for r in rows], int(total)

    def get_schedule(self, schedule_id: str) -> Schedule | None:
        try:
            uuid.UUID(str(schedule_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(ScheduleRow, schedule_id)
            return row_to_schedule(row) if row is not None else None

    def create_schedule(self, schedule: Schedule) -> Schedule:
        with self._sf() as session:
            row = ScheduleRow(**{field: getattr(schedule, field) for field in SCHEDULE_FIELDS})
            session.add(row)
            session.commit()
            session.refresh(row)
            return row_to_schedule(row)

    def list_schedules(self, *, enabled: bool | None = None) -> list[Schedule]:
        conditions = []
        if enabled is not None:
            conditions.append(ScheduleRow.enabled == enabled)
        with self._sf() as session:
            rows = (
                session.execute(
                    select(ScheduleRow)
                    .where(*conditions)
                    .order_by(ScheduleRow.next_run_at.asc(), ScheduleRow.id.asc())
                )
                .scalars()
                .all()
            )
            return [row_to_schedule(r) for r in rows]

    def update_schedule(self, schedule: Schedule) -> Schedule | None:
        try:
            uuid.UUID(str(schedule.id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(ScheduleRow, schedule.id)
            if row is None:
                return None
            for field in SCHEDULE_FIELDS[1:]:
                setattr(row, field, getattr(schedule, field))
            session.commit()
            session.refresh(row)
            return row_to_schedule(row)

    # -- MCP registry -----------------------------------------------------

    def create_mcp_server(self, server: McpServer) -> McpServer:
        with self._sf() as session:
            row = McpServerRow(
                id=server.id,
                name=server.name,
                transport=server.transport,
                endpoint=server.endpoint,
                version=server.version,
                env_refs=list(server.env_refs),
                description=server.description,
                health=server.health,
                health_checked_at=server.health_checked_at,
                created_at=server.created_at,
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise McpServerNameExists(f"mcp server {server.name!r} already exists") from exc
            session.refresh(row)
            return row_to_mcp_server(row)

    def get_mcp_server(self, server_id: str) -> McpServer | None:
        try:
            uuid.UUID(str(server_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(McpServerRow, server_id)
            return row_to_mcp_server(row) if row is not None else None

    def find_mcp_server_by_name(self, name: str) -> McpServer | None:
        with self._sf() as session:
            row = session.execute(
                select(McpServerRow).where(McpServerRow.name == name)
            ).scalar_one_or_none()
            return row_to_mcp_server(row) if row is not None else None

    def list_mcp_servers(self) -> list[McpServer]:
        with self._sf() as session:
            rows = (
                session.execute(
                    select(McpServerRow).order_by(
                        McpServerRow.name.asc(), McpServerRow.id.asc()
                    )
                )
                .scalars()
                .all()
            )
            return [row_to_mcp_server(row) for row in rows]

    def update_mcp_server_health(
        self, server_id: str, health: str, checked_at: datetime
    ) -> McpServer | None:
        try:
            uuid.UUID(str(server_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(McpServerRow, server_id)
            if row is None:
                return None
            row.health = health
            row.health_checked_at = checked_at
            session.commit()
            session.refresh(row)
            return row_to_mcp_server(row)

    def get_tool_definition(
        self, server_id: str, name: str, version: str
    ) -> ToolDefinition | None:
        try:
            uuid.UUID(str(server_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.execute(
                select(ToolDefinitionRow).where(
                    ToolDefinitionRow.server_id == server_id,
                    ToolDefinitionRow.name == name,
                    ToolDefinitionRow.version == version,
                )
            ).scalar_one_or_none()
            return row_to_tool_definition(row) if row is not None else None

    def create_tool_definition(self, tool: ToolDefinition) -> ToolDefinition:
        with self._sf() as session:
            row = ToolDefinitionRow(
                id=tool.id,
                server_id=tool.server_id,
                name=tool.name,
                version=tool.version,
                input_schema=tool.input_schema,
                output_schema=tool.output_schema,
                schema_hash=tool.schema_hash,
                risk_class=tool.risk_class,
                created_at=tool.created_at,
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ToolDefinitionExists(
                    f"tool {tool.name}@{tool.version} already exists"
                ) from exc
            session.refresh(row)
            return row_to_tool_definition(row)

    def list_tool_definitions(
        self,
        *,
        server_id: str | None = None,
        name: str | None = None,
    ) -> list[ToolDefinition]:
        conditions = []
        if server_id is not None:
            conditions.append(ToolDefinitionRow.server_id == server_id)
        if name is not None:
            conditions.append(ToolDefinitionRow.name == name)
        with self._sf() as session:
            rows = (
                session.execute(
                    select(ToolDefinitionRow)
                    .where(*conditions)
                    .order_by(
                        ToolDefinitionRow.server_id.asc(),
                        ToolDefinitionRow.name.asc(),
                        ToolDefinitionRow.version.asc(),
                        ToolDefinitionRow.id.asc(),
                    )
                )
                .scalars()
                .all()
            )
            return [row_to_tool_definition(row) for row in rows]

    # -- M4 policy rules, tool calls and audit ----------------------------

    def create_policy_rule(self, rule: PolicyRule) -> PolicyRule:
        with self._sf() as session:
            row = self._policy_rule_row(rule)
            session.add(row)
            session.commit()
            session.refresh(row)
            return row_to_policy_rule(row)

    @staticmethod
    def _policy_rule_row(rule: PolicyRule) -> PolicyRuleRow:
        return PolicyRuleRow(
            id=rule.id,
            rule_version=rule.rule_version,
            tool_name=rule.tool_name,
            tool_version=rule.tool_version,
            effect=rule.effect,
            conditions=rule.conditions,
            priority=rule.priority,
            enabled=rule.enabled,
            created_at=rule.created_at,
            created_by=rule.created_by,
        )

    def get_policy_rule(self, rule_id: str) -> PolicyRule | None:
        with self._sf() as session:
            row = session.get(PolicyRuleRow, rule_id)
            return row_to_policy_rule(row) if row is not None else None

    def supersede_policy_rule(
        self, old_rule_id: str, new_rule: PolicyRule
    ) -> PolicyRule:
        """Insert the new version and disable the old row in one transaction."""
        with self._sf() as session:
            old = session.get(PolicyRuleRow, old_rule_id)
            if old is None:
                raise PolicyRuleNotFound(f"policy rule {old_rule_id} not found")
            old.enabled = False
            row = self._policy_rule_row(new_rule)
            session.add(row)
            session.commit()
            session.refresh(row)
            return row_to_policy_rule(row)

    def list_policy_rules(
        self, *, enabled: bool | None = None, tool_name: str | None = None
    ) -> list[PolicyRule]:
        conditions = []
        if enabled is not None:
            conditions.append(PolicyRuleRow.enabled == enabled)
        if tool_name is not None:
            conditions.append(PolicyRuleRow.tool_name == tool_name)
        with self._sf() as session:
            rows = (
                session.execute(
                    select(PolicyRuleRow)
                    .where(*conditions)
                    .order_by(
                        PolicyRuleRow.priority.desc(),
                        PolicyRuleRow.rule_version.desc(),
                        PolicyRuleRow.id.asc(),
                    )
                )
                .scalars()
                .all()
            )
            return [row_to_policy_rule(row) for row in rows]

    # -- M5 fixture sets -------------------------------------------------

    def create_fixture_set(
        self, fixture_set: FixtureSet, fixtures: Sequence[Fixture]
    ) -> FixtureSet:
        with self._sf() as session:
            row = FixtureSetRow(
                id=fixture_set.id,
                name=fixture_set.name,
                source=fixture_set.source,
                item_count=fixture_set.item_count,
                hash=fixture_set.hash,
                created_at=fixture_set.created_at,
            )
            session.add(row)
            try:
                session.flush()
                for fixture in fixtures:
                    session.add(
                        FixtureRow(
                            id=fixture.id,
                            set_id=fixture.set_id,
                            name=fixture.name,
                            payload=fixture.payload,
                            payload_hash=fixture.payload_hash,
                        )
                    )
                session.commit()
            except IntegrityError:
                session.rollback()
                raise
            session.refresh(row)
            return row_to_fixture_set(row)

    def get_fixture_set(self, set_id: str) -> FixtureSet | None:
        try:
            uuid.UUID(str(set_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(FixtureSetRow, set_id)
            return row_to_fixture_set(row) if row is not None else None

    def find_fixture_set_by_hash(self, set_hash: str) -> FixtureSet | None:
        with self._sf() as session:
            row = session.execute(
                select(FixtureSetRow)
                .where(FixtureSetRow.hash == set_hash)
                .order_by(FixtureSetRow.created_at.asc(), FixtureSetRow.id.asc())
                .limit(1)
            ).scalar_one_or_none()
            return row_to_fixture_set(row) if row is not None else None

    def list_fixture_sets(self) -> list[FixtureSet]:
        with self._sf() as session:
            rows = (
                session.execute(
                    select(FixtureSetRow).order_by(
                        FixtureSetRow.created_at.desc(),
                        FixtureSetRow.name.asc(),
                        FixtureSetRow.id.asc(),
                    )
                )
                .scalars()
                .all()
            )
            return [row_to_fixture_set(row) for row in rows]

    def list_fixtures(
        self, set_id: str, *, limit: int = 20, offset: int = 0
    ) -> tuple[list[Fixture], int]:
        try:
            uuid.UUID(str(set_id))
        except (ValueError, TypeError, AttributeError):
            return [], 0
        with self._sf() as session:
            total = session.execute(
                select(func.count())
                .select_from(FixtureRow)
                .where(FixtureRow.set_id == set_id)
            ).scalar_one()
            rows = (
                session.execute(
                    select(FixtureRow)
                    .where(FixtureRow.set_id == set_id)
                    .order_by(FixtureRow.name.asc(), FixtureRow.id.asc())
                    .limit(limit)
                    .offset(offset)
                )
                .scalars()
                .all()
            )
            return [row_to_fixture(row) for row in rows], int(total)

    # -- M5 diff jobs and items ------------------------------------------

    def create_diff_job(self, job: DiffJob) -> DiffJob:
        with self._sf() as session:
            row = DiffJobRow(
                id=job.id,
                base_version_id=job.base_version_id,
                candidate_version_id=job.candidate_version_id,
                fixture_set_id=job.fixture_set_id,
                status=job.status,
                settings=job.settings,
                summary=job.summary,
                provenance=job.provenance,
                error_code=job.error_code,
                created_at=job.created_at,
                started_at=job.started_at,
                finished_at=job.finished_at,
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                raise
            session.refresh(row)
            return row_to_diff_job(row)

    def get_diff_job(self, diff_id: str) -> DiffJob | None:
        try:
            uuid.UUID(str(diff_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(DiffJobRow, diff_id)
            return row_to_diff_job(row) if row is not None else None

    def list_diff_jobs(self, *, status: str | None = None) -> list[DiffJob]:
        with self._sf() as session:
            stmt = select(DiffJobRow)
            if status is not None:
                stmt = stmt.where(DiffJobRow.status == status)
            rows = (
                session.execute(
                    stmt.order_by(DiffJobRow.created_at.desc(), DiffJobRow.id.asc())
                )
                .scalars()
                .all()
            )
            return [row_to_diff_job(row) for row in rows]

    def transition_diff_job(
        self,
        diff_id: str,
        *,
        expected_status: str,
        to_status: str,
        changes: dict[str, Any],
    ) -> DiffJob | None:
        with self._sf() as session:
            values: dict[str, Any] = {"status": to_status}
            for key in (
                "summary",
                "provenance",
                "error_code",
                "started_at",
                "finished_at",
            ):
                if key in changes:
                    values[key] = changes[key]
            result = session.execute(
                update(DiffJobRow)
                .where(
                    DiffJobRow.id == diff_id,
                    DiffJobRow.status == expected_status,
                )
                .values(**values)
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:
                session.rollback()
                return None
            session.commit()
            row = session.get(DiffJobRow, diff_id)
            return row_to_diff_job(row) if row is not None else None

    def create_diff_items(self, items: Sequence[DiffItem]) -> list[DiffItem]:
        if not items:
            return []
        with self._sf() as session:
            rows = [
                DiffItemRow(
                    id=item.id,
                    diff_id=item.diff_id,
                    fixture_id=item.fixture_id,
                    base_run_id=item.base_run_id,
                    candidate_run_id=item.candidate_run_id,
                    outcome_base=item.outcome_base,
                    outcome_candidate=item.outcome_candidate,
                    latency_base_ms=item.latency_base_ms,
                    latency_candidate_ms=item.latency_candidate_ms,
                    cost_base=item.cost_base,
                    cost_candidate=item.cost_candidate,
                    tokens_base=item.tokens_base,
                    tokens_candidate=item.tokens_candidate,
                    flags=list(item.flags),
                    explanation_codes=list(item.explanation_codes),
                    excluded_side=item.excluded_side,
                    exclusion_reason=item.exclusion_reason,
                )
                for item in items
            ]
            session.add_all(rows)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                raise
            return [row_to_diff_item(row) for row in rows]

    def list_diff_items(self, diff_id: str) -> list[DiffItem]:
        try:
            uuid.UUID(str(diff_id))
        except (ValueError, TypeError, AttributeError):
            return []
        with self._sf() as session:
            rows = (
                session.execute(
                    select(DiffItemRow)
                    .join(FixtureRow, DiffItemRow.fixture_id == FixtureRow.id)
                    .where(DiffItemRow.diff_id == diff_id)
                    .order_by(
                        FixtureRow.name.asc(),
                        DiffItemRow.fixture_id.asc(),
                        DiffItemRow.id.asc(),
                    )
                )
                .scalars()
                .all()
            )
            return [row_to_diff_item(row) for row in rows]

    # -- M5 agent/version registry ---------------------------------------

    def get_agent_by_name(self, name: str) -> Agent | None:
        with self._sf() as session:
            row = session.execute(
                select(AgentRow).where(AgentRow.name == name)
            ).scalar_one_or_none()
            return row_to_agent(row) if row is not None else None

    def ensure_agent(self, name: str, created_at: datetime) -> Agent:
        with self._sf() as session:
            row = session.execute(
                select(AgentRow).where(AgentRow.name == name)
            ).scalar_one_or_none()
            if row is not None:
                return row_to_agent(row)
            row = AgentRow(id=str(uuid.uuid4()), name=name, created_at=created_at)
            session.add(row)
            try:
                session.commit()
            except IntegrityError:
                session.rollback()
                existing = session.execute(
                    select(AgentRow).where(AgentRow.name == name)
                ).scalar_one()
                return row_to_agent(existing)
            session.refresh(row)
            return row_to_agent(row)

    def create_agent_version(self, version: AgentVersion) -> AgentVersion:
        with self._sf() as session:
            row = AgentVersionRow(
                id=version.id,
                agent_id=version.agent_id,
                version=version.version,
                model=version.model,
                prompt_ref=version.prompt_ref,
                tools=version.tools,
                settings=version.settings,
                config_hash=version.config_hash,
                created_at=version.created_at,
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                orig = exc.orig
                diag = getattr(orig, "diag", None)
                constraint = getattr(diag, "constraint_name", None) or ""
                if "uq_agent_versions_agent_version" in f"{constraint} {orig}":
                    raise AgentVersionConflict(
                        f"agent version {version.version} already exists"
                    ) from exc
                raise
            session.refresh(row)
            return row_to_agent_version(row, version.agent_name)

    def get_agent_version(self, version_id: str) -> AgentVersion | None:
        try:
            uuid.UUID(str(version_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            result = session.execute(
                select(AgentVersionRow, AgentRow.name)
                .join(AgentRow, AgentVersionRow.agent_id == AgentRow.id)
                .where(AgentVersionRow.id == version_id)
            ).first()
            if result is None:
                return None
            return row_to_agent_version(result[0], result[1])

    def list_agent_versions(self, agent_id: str) -> list[AgentVersion]:
        try:
            uuid.UUID(str(agent_id))
        except (ValueError, TypeError, AttributeError):
            return []
        with self._sf() as session:
            rows = session.execute(
                select(AgentVersionRow, AgentRow.name)
                .join(AgentRow, AgentVersionRow.agent_id == AgentRow.id)
                .where(AgentVersionRow.agent_id == agent_id)
                .order_by(
                    AgentVersionRow.created_at.asc(),
                    AgentVersionRow.version.asc(),
                    AgentVersionRow.id.asc(),
                )
            ).all()
            return [row_to_agent_version(row[0], row[1]) for row in rows]

    def find_tool_definition(self, name: str, version: str) -> ToolDefinition | None:
        with self._sf() as session:
            row = session.execute(
                select(ToolDefinitionRow)
                .where(
                    ToolDefinitionRow.name == name,
                    ToolDefinitionRow.version == version,
                )
                .order_by(
                    ToolDefinitionRow.server_id.asc(),
                    ToolDefinitionRow.id.asc(),
                )
                .limit(1)
            ).scalar_one_or_none()
            return row_to_tool_definition(row) if row is not None else None

    # -- run budgets and model calls --------------------------------------

    def create_run_budget(self, budget: RunBudget) -> RunBudget:
        with self._sf() as session:
            row = RunBudgetRow(
                run_id=budget.run_id,
                tokens_in_limit=budget.tokens_in_limit,
                tokens_out_limit=budget.tokens_out_limit,
                cost_limit_usd=budget.cost_limit_usd,
                tokens_in_used=budget.tokens_in_used,
                tokens_out_used=budget.tokens_out_used,
                cost_used_usd=budget.cost_used_usd,
                overruns=budget.overruns,
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise BudgetExists(
                    f"budget for run {budget.run_id} already exists"
                ) from exc
            session.refresh(row)
            return row_to_run_budget(row)

    def get_run_budget(self, run_id: str) -> RunBudget | None:
        with self._sf() as session:
            row = session.get(RunBudgetRow, run_id)
            return row_to_run_budget(row) if row is not None else None

    def record_model_call(
        self,
        call: ModelCall,
        *,
        tokens_in_delta: int = 0,
        tokens_out_delta: int = 0,
        cost_delta: Decimal = Decimal("0"),
        check_overrun: bool = True,
    ) -> ModelCall:
        with self._sf() as session:
            row = ModelCallRow(
                id=call.id,
                run_id=call.run_id,
                attempt_token=call.attempt_token,
                provider=call.provider,
                model=call.model,
                pricing_version=call.pricing_version,
                prompt_tokens=call.prompt_tokens,
                completion_tokens=call.completion_tokens,
                cost_usd=call.cost_usd,
                tokens_unknown=call.tokens_unknown,
                outcome=call.outcome,
                created_at=call.created_at,
            )
            session.add(row)
            values: dict[str, Any] = {
                "tokens_in_used": RunBudgetRow.tokens_in_used + tokens_in_delta,
                "tokens_out_used": RunBudgetRow.tokens_out_used + tokens_out_delta,
                "cost_used_usd": RunBudgetRow.cost_used_usd + cost_delta,
            }
            if check_overrun:
                overrun_condition = or_(
                    RunBudgetRow.tokens_in_used + tokens_in_delta
                    > RunBudgetRow.tokens_in_limit,
                    RunBudgetRow.tokens_out_used + tokens_out_delta
                    > RunBudgetRow.tokens_out_limit,
                    RunBudgetRow.cost_used_usd + cost_delta
                    > RunBudgetRow.cost_limit_usd,
                )
                values["overruns"] = RunBudgetRow.overruns + case(
                    (overrun_condition, 1), else_=0
                )
            session.execute(
                update(RunBudgetRow)
                .where(RunBudgetRow.run_id == call.run_id)
                .values(**values)
            )
            session.commit()
            session.refresh(row)
            return row_to_model_call(row)

    def get_model_call(self, model_call_id: str) -> ModelCall | None:
        try:
            uuid.UUID(str(model_call_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(ModelCallRow, model_call_id)
            return row_to_model_call(row) if row is not None else None

    def list_model_calls(self, *, run_id: str | None = None) -> list[ModelCall]:
        conditions = []
        if run_id is not None:
            conditions.append(ModelCallRow.run_id == run_id)
        with self._sf() as session:
            rows = (
                session.execute(
                    select(ModelCallRow)
                    .where(*conditions)
                    .order_by(ModelCallRow.created_at.asc(), ModelCallRow.id.asc())
                )
                .scalars()
                .all()
            )
            return [row_to_model_call(row) for row in rows]

    def create_tool_call(self, call: ToolCall) -> ToolCall:
        with self._sf() as session:
            row = ToolCallRow(
                id=call.id,
                run_id=call.run_id,
                attempt_token=call.attempt_token,
                step=call.step,
                tool_name=call.tool_name,
                tool_version=call.tool_version,
                args_hash=call.args_hash,
                args_summary=call.args_summary,
                status=call.status,
                policy_rule_id=call.policy_rule_id,
                reason_code=call.reason_code,
                started_at=call.started_at,
                finished_at=call.finished_at,
                latency_ms=call.latency_ms,
                output_bytes=call.output_bytes,
                result_summary=call.result_summary,
                error_code=call.error_code,
                audit_id=call.audit_id,
                approval_id=call.approval_id,
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise ToolCallExists(
                    f"tool call step {call.step} already exists for attempt"
                ) from exc
            session.refresh(row)
            return row_to_tool_call(row)

    def get_tool_call(self, tool_call_id: str) -> ToolCall | None:
        try:
            uuid.UUID(str(tool_call_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(ToolCallRow, tool_call_id)
            return row_to_tool_call(row) if row is not None else None

    def get_tool_call_by_step(
        self, run_id: str, attempt_token: str, step: int
    ) -> ToolCall | None:
        with self._sf() as session:
            row = session.execute(
                select(ToolCallRow).where(
                    ToolCallRow.run_id == run_id,
                    ToolCallRow.attempt_token == str(attempt_token),
                    ToolCallRow.step == step,
                )
            ).scalar_one_or_none()
            return row_to_tool_call(row) if row is not None else None

    def update_tool_call(self, tool_call_id: str, **changes: Any) -> ToolCall | None:
        allowed = {
            "status",
            "policy_rule_id",
            "reason_code",
            "started_at",
            "finished_at",
            "latency_ms",
            "output_bytes",
            "result_summary",
            "error_code",
            "audit_id",
            "approval_id",
        }
        with self._sf() as session:
            row = session.get(ToolCallRow, tool_call_id)
            if row is None:
                return None
            for key, value in changes.items():
                if key in allowed:
                    setattr(row, key, value)
            session.commit()
            session.refresh(row)
            return row_to_tool_call(row)

    def list_tool_calls(self, *, run_id: str | None = None) -> list[ToolCall]:
        conditions = []
        if run_id is not None:
            conditions.append(ToolCallRow.run_id == run_id)
        with self._sf() as session:
            rows = (
                session.execute(
                    select(ToolCallRow)
                    .where(*conditions)
                    .order_by(ToolCallRow.step.asc(), ToolCallRow.id.asc())
                )
                .scalars()
                .all()
            )
            return [row_to_tool_call(row) for row in rows]

    # -- approval rows ----------------------------------------------------

    def create_approval(self, approval: Approval) -> Approval:
        with self._sf() as session:
            row = ApprovalRow(
                id=approval.id,
                tool_call_id=approval.tool_call_id,
                run_id=approval.run_id,
                attempt_token=approval.attempt_token,
                reason=approval.reason,
                decision=approval.decision,
                decided_by=approval.decided_by,
                decision_reason=approval.decision_reason,
                decided_at=approval.decided_at,
                expires_at=approval.expires_at,
                status=approval.status,
                used_at=approval.used_at,
                used_by_tool_call_id=approval.used_by_tool_call_id,
            )
            session.add(row)
            try:
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                existing = session.execute(
                    select(ApprovalRow.id).where(
                        ApprovalRow.tool_call_id == approval.tool_call_id
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    raise ApprovalExists(
                        f"approval for tool call {approval.tool_call_id} already exists"
                    ) from exc
                raise
            session.refresh(row)
            return row_to_approval(row)

    def get_approval(self, approval_id: str) -> Approval | None:
        try:
            uuid.UUID(str(approval_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.get(ApprovalRow, approval_id)
            return row_to_approval(row) if row is not None else None

    def get_approval_by_tool_call(self, tool_call_id: str) -> Approval | None:
        try:
            uuid.UUID(str(tool_call_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            row = session.execute(
                select(ApprovalRow).where(ApprovalRow.tool_call_id == tool_call_id)
            ).scalar_one_or_none()
            return row_to_approval(row) if row is not None else None

    def list_approvals(
        self, *, status: str | None = None, run_id: str | None = None
    ) -> list[Approval]:
        conditions = []
        if status is not None:
            conditions.append(ApprovalRow.status == status)
        if run_id is not None:
            conditions.append(ApprovalRow.run_id == run_id)
        with self._sf() as session:
            rows = (
                session.execute(
                    select(ApprovalRow)
                    .where(*conditions)
                    .order_by(ApprovalRow.expires_at.asc(), ApprovalRow.id.asc())
                )
                .scalars()
                .all()
            )
            return [row_to_approval(row) for row in rows]

    def update_approval(self, approval_id: str, **changes: Any) -> Approval | None:
        try:
            uuid.UUID(str(approval_id))
        except (ValueError, TypeError, AttributeError):
            return None
        allowed = {
            "status",
            "decision",
            "decided_by",
            "decision_reason",
            "decided_at",
            "expires_at",
            "used_at",
            "used_by_tool_call_id",
        }
        with self._sf() as session:
            row = session.get(ApprovalRow, approval_id)
            if row is None:
                return None
            for key, value in changes.items():
                if key in allowed:
                    setattr(row, key, value)
            session.commit()
            session.refresh(row)
            return row_to_approval(row)

    def transition_approval(
        self,
        approval_id: str,
        *,
        expected_status: str,
        changes: dict[str, Any],
        expected_attempt_token: str | None = None,
    ) -> Approval | None:
        """Guarded state update; zero matching rows returns None."""
        try:
            uuid.UUID(str(approval_id))
        except (ValueError, TypeError, AttributeError):
            return None
        allowed = {
            "status",
            "decision",
            "decided_by",
            "decision_reason",
            "decided_at",
            "expires_at",
            "used_at",
            "used_by_tool_call_id",
        }
        values = {key: value for key, value in changes.items() if key in allowed}
        with self._sf() as session:
            stmt = update(ApprovalRow).where(
                ApprovalRow.id == approval_id,
                ApprovalRow.status == expected_status,
            )
            if expected_attempt_token is not None:
                stmt = stmt.where(
                    ApprovalRow.attempt_token == expected_attempt_token
                )
            result = session.execute(stmt.values(**values))
            if result.rowcount == 0:
                session.rollback()
                return None
            session.commit()
            row = session.get(ApprovalRow, approval_id)
            return row_to_approval(row) if row is not None else None

    def mark_approval_used(
        self,
        approval_id: str,
        *,
        attempt_token: str,
        tool_call_id: str,
        now: datetime,
    ) -> Approval | None:
        """Atomically consume one approved, unexpired approval for its bound call."""
        try:
            uuid.UUID(str(approval_id))
        except (ValueError, TypeError, AttributeError):
            return None
        with self._sf() as session:
            result = session.execute(
                update(ApprovalRow)
                .where(
                    ApprovalRow.id == approval_id,
                    ApprovalRow.status == "approved",
                    ApprovalRow.attempt_token == attempt_token,
                    ApprovalRow.tool_call_id == tool_call_id,
                    ApprovalRow.used_at.is_(None),
                    ApprovalRow.expires_at > now,
                )
                .values(used_at=now, used_by_tool_call_id=tool_call_id)
            )
            if result.rowcount == 0:
                session.rollback()
                return None
            session.commit()
            row = session.get(ApprovalRow, approval_id)
            return row_to_approval(row) if row is not None else None

    def create_audit_event(self, event: AuditEvent) -> AuditEvent:
        with self._sf() as session:
            row = AuditEventRow(
                id=event.id,
                ts=event.ts,
                actor=event.actor,
                run_id=event.run_id,
                attempt_token=event.attempt_token,
                action=event.action,
                tool_name=event.tool_name,
                tool_version=event.tool_version,
                decision=event.decision,
                reason_code=event.reason_code,
                approval_id=event.approval_id,
                latency_ms=event.latency_ms,
                meta=event.meta,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return row_to_audit_event(row)

    def list_audit_events(self, *, run_id: str | None = None) -> list[AuditEvent]:
        conditions = []
        if run_id is not None:
            conditions.append(AuditEventRow.run_id == run_id)
        with self._sf() as session:
            rows = (
                session.execute(
                    select(AuditEventRow)
                    .where(*conditions)
                    .order_by(AuditEventRow.ts.asc(), AuditEventRow.id.asc())
                )
                .scalars()
                .all()
            )
            return [row_to_audit_event(row) for row in rows]

    def oldest_queued_at(self) -> datetime | None:
        with self._sf() as session:
            return session.execute(
                select(func.min(RunRow.created_at)).where(
                    RunRow.status == RunStatus.QUEUED
                )
            ).scalar_one()

    def latest_running_heartbeat_at(self) -> datetime | None:
        with self._sf() as session:
            return session.execute(
                select(func.max(RunRow.heartbeat_at)).where(
                    RunRow.status == RunStatus.RUNNING
                )
            ).scalar_one()

    def count_running(self) -> int:
        with self._sf() as session:
            return int(
                session.execute(
                    select(func.count())
                    .select_from(RunRow)
                    .where(RunRow.status == RunStatus.RUNNING)
                ).scalar_one()
            )

    def list_stale_running(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._sf() as session:
            rows = (
                session.execute(
                    select(RunRow)
                    .where(RunRow.status == RunStatus.RUNNING, RunRow.heartbeat_at < cutoff)
                    .order_by(RunRow.heartbeat_at.asc())
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            return [row_to_run(r) for r in rows]

    def list_queued_before(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._sf() as session:
            rows = (
                session.execute(
                    select(RunRow)
                    .where(
                        RunRow.status == RunStatus.QUEUED,
                        RunRow.available_at <= cutoff,
                    )
                    .order_by(
                        RunRow.available_at.asc(),
                        RunRow.created_at.asc(),
                        RunRow.id.asc(),
                    )
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            return [row_to_run(r) for r in rows]

    def list_expired_leases(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._sf() as session:
            rows = (
                session.execute(
                    select(RunRow)
                    .where(
                        RunRow.status == RunStatus.RUNNING,
                        RunRow.lease_expires_at.is_not(None),
                        RunRow.lease_expires_at < cutoff,
                    )
                    .order_by(RunRow.lease_expires_at.asc(), RunRow.id.asc())
                    .limit(limit)
                )
                .scalars()
                .all()
            )
            return [row_to_run(r) for r in rows]

    # -- write ------------------------------------------------------------

    def create_run(self, run: Run, events: Sequence[RunEvent]) -> Run:
        with self._sf() as session:
            try:
                row = run_row_from_domain(run)
                session.add(row)
                # Flush the run row first: without an ORM relationship SQLAlchemy does not order
                # the insert before child rows, which would violate the run_events FK on PostgreSQL.
                session.flush()
                for seq, event in enumerate(events, start=1):
                    session.add(event_row_from_domain(event, seq))
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                orig = exc.orig
                diag = getattr(orig, "diag", None)
                constraint = getattr(diag, "constraint_name", None) or ""
                detail = f"{constraint} {orig}"
                if "ux_runs_trigger_key" in detail:
                    raise TriggerKeyExists(str(orig)) from exc
                if "uq_runs_agent_idempotency" in detail:
                    raise IdempotencyKeyExists(str(orig)) from exc
                raise
            session.refresh(row)
            return row_to_run(row)

    def append_events(self, run_id: str, events: Sequence[RunEvent]) -> bool:
        """Append trace events with the next contiguous seq; true when the run exists."""
        with self._sf() as session:
            exists = session.get(RunRow, run_id)
            if exists is None:
                return False
            max_seq = session.execute(
                select(func.coalesce(func.max(RunEventRow.seq), 0)).where(
                    RunEventRow.run_id == run_id
                )
            ).scalar_one()
            for offset, event in enumerate(events, start=1):
                session.add(event_row_from_domain(event, int(max_seq) + offset))
            session.commit()
            return True

    def guarded_update(
        self,
        run_id: str,
        *,
        expected_row_version: int,
        expected_status: RunStatus | str,
        changes: dict[str, Any],
        events: Sequence[RunEvent],
        now: datetime,
        bump_version: bool = True,
        extra_conditions: dict[str, Any] | None = None,
    ) -> Run | None:
        """Apply `changes` only if status and row_version still match. Zero rows → None."""
        with self._sf() as session:
            stmt = (
                update(RunRow)
                .where(
                    RunRow.id == run_id,
                    RunRow.status == str(expected_status),
                    RunRow.row_version == expected_row_version,
                )
                .execution_options(synchronize_session=False)
            )
            for key, value in (extra_conditions or {}).items():
                stmt = stmt.where(getattr(RunRow, key) == value)

            values: dict[str, Any] = {}
            for key, value in changes.items():
                if key == "status":
                    value = str(value)
                values[key] = value
            values["updated_at"] = now
            if bump_version:
                values["row_version"] = RunRow.row_version + 1

            result = session.execute(stmt.values(**values))
            if result.rowcount == 0:
                session.rollback()
                return None

            max_seq = session.execute(
                select(func.coalesce(func.max(RunEventRow.seq), 0)).where(
                    RunEventRow.run_id == run_id
                )
            ).scalar_one()
            for offset, event in enumerate(events, start=1):
                session.add(event_row_from_domain(event, int(max_seq) + offset))
            session.commit()
            row = session.get(RunRow, run_id)
            return row_to_run(row) if row is not None else None

    def heartbeat(
        self,
        run_id: str,
        attempt_token: str,
        *,
        now: datetime,
        lease_expires_at: datetime,
    ) -> bool:
        with self._sf() as session:
            result = session.execute(
                update(RunRow)
                .where(
                    RunRow.id == run_id,
                    RunRow.status == RunStatus.RUNNING,
                    RunRow.attempt_token == attempt_token,
                )
                .values(heartbeat_at=now, lease_expires_at=lease_expires_at)
                .execution_options(synchronize_session=False)
            )
            session.commit()
            return result.rowcount > 0
