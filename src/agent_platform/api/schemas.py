"""Request/response schemas for the M1 run API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..domain.models import Run, RunEvent, Schedule


class EchoInput(BaseModel):
    """M1 input contract for the inert EchoRunner (design 001 §Runner and timing)."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    work_seconds: float = Field(default=0.0, ge=0, le=30)
    fail_times: int = Field(default=0, ge=0, le=10)


class SandboxInput(BaseModel):
    """M2 sandbox workload input (image + command + optional workspace manifest ref)."""

    model_config = ConfigDict(extra="forbid")

    image: str = Field(min_length=1, max_length=512)
    command: list[str] = Field(min_length=1, max_length=128)
    workspace_in: str | None = Field(default=None, min_length=1, max_length=512)


class AgentInput(BaseModel):
    """M7 prompt input for the LLM agent runner (bounded single-turn prompt)."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=8000)
    max_steps: int = Field(default=5, ge=1, le=8)

    @field_validator("prompt")
    @classmethod
    def reject_blank_prompt(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("prompt must not be blank")
        return value


class RunCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_name: str = Field(min_length=1, max_length=100)
    agent_version: str = Field(min_length=1, max_length=64)
    input: EchoInput | SandboxInput | AgentInput
    timeout_seconds: int | None = Field(default=None, ge=1, le=3600)
    max_attempts: int | None = Field(default=None, ge=1, le=10)


class RunOut(BaseModel):
    id: str
    agent_name: str
    agent_version: str
    agent_version_id: str | None = None
    trigger_type: str
    trigger_key: str | None = None
    schedule_id: str | None = None
    trace_id: str | None = None
    input: dict[str, Any]
    status: str
    attempt: int
    max_attempts: int
    timeout_seconds: int
    available_at: datetime
    cancel_requested: bool
    started_at: datetime | None
    finished_at: datetime | None
    heartbeat_at: datetime | None
    deadline_at: datetime | None
    row_version: int
    output: dict[str, Any] | None
    error_code: str | None
    error_message: str | None
    created_at: datetime
    updated_at: datetime


class RunListOut(BaseModel):
    items: list[RunOut]
    limit: int
    offset: int
    count: int


class RunEventOut(BaseModel):
    id: str
    run_id: str
    seq: int
    type: str
    from_status: str | None
    to_status: str | None
    attempt: int | None
    code: str | None
    message: str | None
    details: dict[str, Any]
    created_at: datetime | None


class RunEventListOut(BaseModel):
    items: list[RunEventOut]
    limit: int
    offset: int
    count: int
    after_seq: int | None = None


class ScheduleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_name: str = Field(min_length=1, max_length=100)
    agent_version: str = Field(min_length=1, max_length=64)
    cron_expr: str = Field(min_length=1, max_length=64)
    timezone: str = Field(min_length=1, max_length=64)
    input: EchoInput | SandboxInput
    timeout_seconds: int | None = Field(default=None, ge=1, le=3600)
    max_attempts: int | None = Field(default=None, ge=1, le=10)
    enabled: bool = True


class SchedulePatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    cron_expr: str | None = Field(default=None, min_length=1, max_length=64)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)


class ScheduleOut(BaseModel):
    id: str
    agent_name: str
    agent_version: str
    cron_expr: str
    timezone: str
    input: dict[str, Any]
    timeout_seconds: int
    max_attempts: int
    enabled: bool
    next_run_at: datetime
    last_slot_utc: datetime | None
    created_at: datetime
    updated_at: datetime


class ScheduleListOut(BaseModel):
    items: list[ScheduleOut]
    count: int


def to_run_out(run: Run) -> RunOut:
    return RunOut(
        id=run.id,
        agent_name=run.agent_name,
        agent_version=run.agent_version,
        agent_version_id=run.agent_version_id,
        trigger_type=run.trigger_type,
        trigger_key=run.trigger_key,
        schedule_id=run.schedule_id,
        trace_id=run.trace_id,
        input=run.input,
        status=str(run.status),
        attempt=run.attempt,
        max_attempts=run.max_attempts,
        timeout_seconds=run.timeout_seconds,
        available_at=run.available_at,
        cancel_requested=run.cancel_requested,
        started_at=run.started_at,
        finished_at=run.finished_at,
        heartbeat_at=run.heartbeat_at,
        deadline_at=run.deadline_at,
        row_version=run.row_version,
        output=run.output,
        error_code=run.error_code,
        error_message=run.error_message,
        created_at=run.created_at,
        updated_at=run.updated_at,
    )


def to_schedule_out(schedule: Schedule) -> ScheduleOut:
    return ScheduleOut(
        id=schedule.id,
        agent_name=schedule.agent_name,
        agent_version=schedule.agent_version,
        cron_expr=schedule.cron_expr,
        timezone=schedule.timezone,
        input=schedule.input,
        timeout_seconds=schedule.timeout_seconds,
        max_attempts=schedule.max_attempts,
        enabled=schedule.enabled,
        next_run_at=schedule.next_run_at,
        last_slot_utc=schedule.last_slot_utc,
        created_at=schedule.created_at,
        updated_at=schedule.updated_at,
    )


def to_event_out(event: RunEvent) -> RunEventOut:
    return RunEventOut(
        id=event.id,
        run_id=event.run_id,
        seq=int(event.seq or 0),
        type=event.type,
        from_status=str(event.from_status) if event.from_status else None,
        to_status=str(event.to_status) if event.to_status else None,
        attempt=event.attempt,
        code=event.code,
        message=event.message,
        details=event.details or {},
        created_at=event.created_at,
    )
