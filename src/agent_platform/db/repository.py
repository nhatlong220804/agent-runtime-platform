"""SQL repository (PostgreSQL 16) with guarded, version-checked transitions."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import create_engine, func, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from ..domain.errors import (
    IdempotencyKeyExists,
    McpServerNameExists,
    ToolDefinitionExists,
    TriggerKeyExists,
)
from ..domain.models import Run, RunEvent, Schedule
from ..domain.status import RunStatus
from ..mcp.contracts import McpServer, ToolDefinition
from .models import (
    McpServerRow,
    RunEventRow,
    RunRow,
    ScheduleRow,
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
    ) -> tuple[list[Run], int]:
        conditions = []
        if status is not None:
            conditions.append(RunRow.status == status)
        if agent_name is not None:
            conditions.append(RunRow.agent_name == agent_name)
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
