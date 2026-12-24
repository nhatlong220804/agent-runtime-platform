"""Typed domain models and validation bounds for M1."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .errors import InvalidRequest
from .fingerprint import input_size_bytes, request_fingerprint
from .status import RunStatus

# Bounds mirror docs/CONSTRAINTS.md and docs/design/001-runtime.md.
AGENT_NAME_MIN, AGENT_NAME_MAX = 1, 100
AGENT_VERSION_MIN, AGENT_VERSION_MAX = 1, 64
IDEMPOTENCY_KEY_MIN, IDEMPOTENCY_KEY_MAX = 8, 128
TIMEOUT_SECONDS_MIN, TIMEOUT_SECONDS_MAX = 1, 3600
MAX_ATTEMPTS_MIN, MAX_ATTEMPTS_MAX = 1, 10
TRIGGER_KEY_MAX = 128
TRIGGER_TYPES = frozenset({"api", "cron", "webhook", "chat", "diff"})
ERROR_MESSAGE_MAX = 500
EVENT_MESSAGE_MAX = 500

# Event taxonomy used in M1 (see docs/OBSERVABILITY_AND_EVIDENCE.md).
EV_CREATED = "run.created"
EV_QUEUED = "run.queued"
EV_STARTED = "run.started"
EV_HEARTBEAT = "run.heartbeat"
EV_RETRY_SCHEDULED = "run.retry_scheduled"
EV_SUCCEEDED = "run.succeeded"
EV_FAILED = "run.failed"
EV_TIMED_OUT = "run.timed_out"
EV_CANCEL_REQUESTED = "run.cancel_requested"
EV_CANCELLED = "run.cancelled"
EV_RECOVERED = "run.recovered"
EV_APPROVAL_REQUESTED = "approval.requested"
EV_RESUMED = "run.resumed"
EV_AGENT_MODEL_CALL = "agent.model_call"
EV_AGENT_MODEL_RESPONSE = "agent.model_response"
EV_AGENT_ANSWER = "agent.answer"
EV_TOOL_REQUESTED = "tool.requested"
EV_TOOL_RESULT = "tool.result"
TAXONOMY_EVENTS = frozenset(
    {
        EV_CREATED,
        EV_QUEUED,
        EV_STARTED,
        EV_HEARTBEAT,
        EV_RETRY_SCHEDULED,
        EV_SUCCEEDED,
        EV_FAILED,
        EV_TIMED_OUT,
        EV_CANCEL_REQUESTED,
        EV_CANCELLED,
        EV_RECOVERED,
        EV_APPROVAL_REQUESTED,
        EV_RESUMED,
        EV_AGENT_MODEL_CALL,
        EV_AGENT_MODEL_RESPONSE,
        EV_AGENT_ANSWER,
        EV_TOOL_REQUESTED,
        EV_TOOL_RESULT,
    }
)


def _bounded_str(value: Any, name: str, lo: int, hi: int) -> str:
    if not isinstance(value, str):
        raise InvalidRequest(f"{name} must be a string")
    if not (lo <= len(value) <= hi):
        raise InvalidRequest(f"{name} length must be between {lo} and {hi}")
    return value


def validate_run_spec(
    *,
    agent_name: str,
    agent_version: str,
    input: dict[str, Any],
    timeout_seconds: int,
    max_attempts: int,
    max_input_bytes: int,
) -> None:
    _bounded_str(agent_name, "agent_name", AGENT_NAME_MIN, AGENT_NAME_MAX)
    _bounded_str(agent_version, "agent_version", AGENT_VERSION_MIN, AGENT_VERSION_MAX)
    if not isinstance(input, dict):
        raise InvalidRequest("input must be a JSON object")
    if input_size_bytes(input) > max_input_bytes:
        raise InvalidRequest(f"input exceeds {max_input_bytes} bytes")
    if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool):
        raise InvalidRequest("timeout_seconds must be an integer")
    if not (TIMEOUT_SECONDS_MIN <= timeout_seconds <= TIMEOUT_SECONDS_MAX):
        raise InvalidRequest(
            f"timeout_seconds must be between {TIMEOUT_SECONDS_MIN} and {TIMEOUT_SECONDS_MAX}"
        )
    if not isinstance(max_attempts, int) or isinstance(max_attempts, bool):
        raise InvalidRequest("max_attempts must be an integer")
    if not (MAX_ATTEMPTS_MIN <= max_attempts <= MAX_ATTEMPTS_MAX):
        raise InvalidRequest(
            f"max_attempts must be between {MAX_ATTEMPTS_MIN} and {MAX_ATTEMPTS_MAX}"
        )


def validate_create_request(
    *,
    agent_name: str,
    agent_version: str,
    input: dict[str, Any],
    timeout_seconds: int,
    max_attempts: int,
    idempotency_key: str,
    max_input_bytes: int,
) -> None:
    validate_run_spec(
        agent_name=agent_name,
        agent_version=agent_version,
        input=input,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
        max_input_bytes=max_input_bytes,
    )
    if not isinstance(idempotency_key, str) or not (
        IDEMPOTENCY_KEY_MIN <= len(idempotency_key) <= IDEMPOTENCY_KEY_MAX
    ):
        raise InvalidRequest(
            f"Idempotency-Key must be a string of {IDEMPOTENCY_KEY_MIN}.."
            f"{IDEMPOTENCY_KEY_MAX} characters"
        )


@dataclass(frozen=True)
class Run:
    id: str
    agent_name: str
    agent_version: str
    trigger_type: str
    input: dict[str, Any]
    request_hash: str
    idempotency_key: str
    status: RunStatus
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
    trigger_key: str | None = None
    schedule_id: str | None = None
    attempt_token: str | None = None
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    trace_id: str | None = None
    state: dict[str, Any] = field(default_factory=dict)
    agent_version_id: str | None = None


@dataclass(frozen=True)
class Schedule:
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


@dataclass(frozen=True)
class RunEvent:
    id: str
    run_id: str
    seq: int | None
    type: str
    from_status: RunStatus | None
    to_status: RunStatus | None
    attempt: int | None
    code: str | None
    message: str | None
    details: dict[str, Any] = field(default_factory=dict)
    created_at: datetime | None = None


def chat_trigger_key(agent_name: str, idempotency_key: str) -> str:
    """Deterministic chat trigger key scoped per agent, without exposing the raw key."""
    material = f"chat|{agent_name}|{idempotency_key}".encode()
    return hashlib.sha256(material).hexdigest()


def validate_trigger_identity(
    *, trigger_type: str, trigger_key: str | None, schedule_id: str | None
) -> None:
    if trigger_type not in TRIGGER_TYPES:
        raise InvalidRequest(f"unknown trigger_type: {trigger_type}")
    if trigger_key is not None and (
        not isinstance(trigger_key, str) or not (1 <= len(trigger_key) <= TRIGGER_KEY_MAX)
    ):
        raise InvalidRequest(
            f"trigger_key must be a string of 1..{TRIGGER_KEY_MAX} characters"
        )
    if schedule_id is not None and not isinstance(schedule_id, str):
        raise InvalidRequest("schedule_id must be a string")


def new_run(
    *,
    agent_name: str,
    agent_version: str,
    input: dict[str, Any],
    timeout_seconds: int,
    max_attempts: int,
    idempotency_key: str,
    now: datetime,
    trigger_type: str = "api",
    trigger_key: str | None = None,
    schedule_id: str | None = None,
    trace_id: str | None = None,
    agent_version_id: str | None = None,
) -> tuple[Run, list[RunEvent]]:
    """Build a brand-new queued run and its two initial events (created, queued)."""
    validate_trigger_identity(
        trigger_type=trigger_type, trigger_key=trigger_key, schedule_id=schedule_id
    )
    if trace_id is not None and (
        not isinstance(trace_id, str) or not (1 <= len(trace_id) <= 32)
    ):
        raise InvalidRequest("trace_id must be a string of 1..32 characters")
    run_id = str(uuid.uuid4())
    fingerprint = request_fingerprint(
        agent_name=agent_name,
        agent_version=agent_version,
        input=input,
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
    )
    run = Run(
        id=run_id,
        agent_name=agent_name,
        agent_version=agent_version,
        trigger_type=trigger_type,
        input=input,
        request_hash=fingerprint,
        idempotency_key=idempotency_key,
        status=RunStatus.QUEUED,
        attempt=0,
        max_attempts=max_attempts,
        timeout_seconds=timeout_seconds,
        available_at=now,
        cancel_requested=False,
        started_at=None,
        finished_at=None,
        heartbeat_at=None,
        deadline_at=None,
        row_version=1,
        output=None,
        error_code=None,
        error_message=None,
        created_at=now,
        updated_at=now,
        trigger_key=trigger_key,
        schedule_id=schedule_id,
        trace_id=trace_id,
        state={},
        agent_version_id=agent_version_id,
    )
    events = [
        new_event(
            run_id=run_id,
            event_type=EV_CREATED,
            created_at=now,
            to_status=RunStatus.QUEUED,
            attempt=0,
            details={"agent_name": agent_name, "agent_version": agent_version},
        ),
        new_event(
            run_id=run_id,
            event_type=EV_QUEUED,
            created_at=now,
            from_status=RunStatus.QUEUED,
            to_status=RunStatus.QUEUED,
            attempt=0,
            details={"available_at": now.isoformat()},
        ),
    ]
    return run, events


def new_event(
    *,
    run_id: str,
    event_type: str,
    created_at: datetime,
    from_status: RunStatus | None = None,
    to_status: RunStatus | None = None,
    attempt: int | None = None,
    code: str | None = None,
    message: str | None = None,
    details: dict[str, Any] | None = None,
) -> RunEvent:
    if message is not None and len(message) > EVENT_MESSAGE_MAX:
        message = message[:EVENT_MESSAGE_MAX]
    return RunEvent(
        id=str(uuid.uuid4()),
        run_id=run_id,
        seq=None,
        type=event_type,
        from_status=from_status,
        to_status=to_status,
        attempt=attempt,
        code=code,
        message=message,
        details=details or {},
        created_at=created_at,
    )


def clamp_message(message: str | None) -> str | None:
    if message is None:
        return None
    return message[:ERROR_MESSAGE_MAX]
