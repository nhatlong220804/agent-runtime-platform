"""M4-T14 tool-call history and sanitised audit query API.

Audit and history rows are read-only views over persisted gateway/approval records. The API
never returns raw tool output or raw arguments; summaries are sanitised again at read time so
legacy rows or accidentally sensitive values cannot leak through the query endpoint.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel

from ..domain.errors import RunNotFound
from ..mcp.contracts import AuditEvent, ToolCall
from ..observability.logs import redact_text, sanitize_fields
from ..policy.contracts import PolicyRule
from ..service.runs import RunService


class ToolCallHistoryOut(BaseModel):
    id: str
    run_id: str
    attempt_token: str
    step: int
    tool_name: str
    tool_version: str
    args_hash: str
    args_summary: dict[str, Any]
    status: str
    policy_rule_id: str | None
    policy_rule_version: int | None
    policy_effect: str | None
    reason_code: str | None
    started_at: datetime | None
    finished_at: datetime | None
    latency_ms: int | None
    output_bytes: int | None
    result_summary: dict[str, Any] | None
    error_code: str | None
    audit_id: str | None
    approval_id: str | None


class ToolCallHistoryListOut(BaseModel):
    run_id: str
    items: list[ToolCallHistoryOut]
    count: int


class AuditEventOut(BaseModel):
    id: str
    ts: datetime
    actor: str
    run_id: str | None
    attempt_token: str | None
    action: str
    tool_name: str | None
    tool_version: str | None
    decision: str | None
    reason_code: str | None
    approval_id: str | None
    latency_ms: int | None
    meta: dict[str, Any]


class AuditListOut(BaseModel):
    items: list[AuditEventOut]
    count: int


def _canonical_run_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError) as exc:
        raise RunNotFound(f"run {value} not found") from exc


def _clean_text(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    return value


def _clean_summary(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        return {"value": redact_text(str(value))}
    return sanitize_fields(value)


def to_tool_call_history_out(
    call: ToolCall, rule: PolicyRule | None
) -> ToolCallHistoryOut:
    return ToolCallHistoryOut(
        id=call.id,
        run_id=call.run_id,
        attempt_token=_clean_text(call.attempt_token),
        step=call.step,
        tool_name=_clean_text(call.tool_name),
        tool_version=_clean_text(call.tool_version),
        args_hash=_clean_text(call.args_hash),
        args_summary=_clean_summary(call.args_summary) or {},
        status=_clean_text(call.status),
        policy_rule_id=_clean_text(call.policy_rule_id),
        policy_rule_version=rule.rule_version if rule is not None else None,
        policy_effect=_clean_text(rule.effect) if rule is not None else None,
        reason_code=_clean_text(call.reason_code),
        started_at=call.started_at,
        finished_at=call.finished_at,
        latency_ms=call.latency_ms,
        output_bytes=call.output_bytes,
        result_summary=_clean_summary(call.result_summary),
        error_code=_clean_text(call.error_code),
        audit_id=_clean_text(call.audit_id),
        approval_id=_clean_text(call.approval_id),
    )


def to_audit_event_out(event: AuditEvent) -> AuditEventOut:
    return AuditEventOut(
        id=_clean_text(event.id),
        ts=event.ts,
        actor=_clean_text(event.actor) or "",
        run_id=_clean_text(event.run_id),
        attempt_token=_clean_text(event.attempt_token),
        action=_clean_text(event.action) or "",
        tool_name=_clean_text(event.tool_name),
        tool_version=_clean_text(event.tool_version),
        decision=_clean_text(event.decision),
        reason_code=_clean_text(event.reason_code),
        approval_id=_clean_text(event.approval_id),
        latency_ms=event.latency_ms,
        meta=sanitize_fields(event.meta) if isinstance(event.meta, dict) else {},
    )


def build_audit_router(*, repository: Any, service: RunService) -> APIRouter:
    router = APIRouter()

    @router.get("/runs/{run_id}/tool-calls", response_model=ToolCallHistoryListOut)
    def list_run_tool_calls(run_id: str) -> ToolCallHistoryListOut:
        canonical = _canonical_run_id(run_id)
        service.get_run(canonical)
        items: list[ToolCallHistoryOut] = []
        for call in repository.list_tool_calls(run_id=canonical):
            rule = (
                repository.get_policy_rule(call.policy_rule_id)
                if call.policy_rule_id
                else None
            )
            items.append(to_tool_call_history_out(call, rule))
        return ToolCallHistoryListOut(
            run_id=canonical,
            items=items,
            count=len(items),
        )

    @router.get("/audit", response_model=AuditListOut)
    def list_audit_events(
        run_id: str | None = Query(default=None),
    ) -> AuditListOut:
        canonical: str | None = None
        if run_id is not None:
            canonical = _canonical_run_id(run_id)
            service.get_run(canonical)
        events = repository.list_audit_events(run_id=canonical)
        items = [to_audit_event_out(event) for event in events]
        return AuditListOut(items=items, count=len(items))

    return router


__all__ = [
    "AuditEventOut",
    "AuditListOut",
    "ToolCallHistoryListOut",
    "ToolCallHistoryOut",
    "build_audit_router",
    "to_audit_event_out",
    "to_tool_call_history_out",
]
