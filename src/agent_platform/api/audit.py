"""M4-T14 read-only tool-call history and sanitised audit query endpoints.

Both endpoints are server-side projections over persisted gateway/approval records. They
never return raw tool output or raw arguments, sort deterministically, validate run ids
against the run store, and re-sanitise everything at read time as defence in depth.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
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


def canonical_run_id(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise RunNotFound(f"run {value} not found") from exc


def _clean(value: str | None) -> str | None:
    return redact_text(value) if isinstance(value, str) else value


def _clean_required(value: str) -> str:
    return redact_text(value) if isinstance(value, str) else ""


def _sanitize_mapping(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        return sanitize_fields(value)
    return {"value": redact_text(str(value))}


def _sanitize_meta(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return sanitize_fields(value)
    return {}


def to_tool_call_history_out(
    call: ToolCall, rule: PolicyRule | None
) -> ToolCallHistoryOut:
    return ToolCallHistoryOut(
        id=_clean_required(call.id),
        run_id=_clean_required(call.run_id),
        attempt_token=_clean_required(call.attempt_token),
        step=call.step,
        tool_name=_clean_required(call.tool_name),
        tool_version=_clean_required(call.tool_version),
        args_hash=_clean_required(call.args_hash),
        args_summary=_sanitize_mapping(call.args_summary) or {},
        status=_clean_required(call.status),
        policy_rule_id=_clean(call.policy_rule_id),
        policy_rule_version=rule.rule_version if rule is not None else None,
        policy_effect=_clean(rule.effect) if rule is not None else None,
        reason_code=_clean(call.reason_code),
        started_at=call.started_at,
        finished_at=call.finished_at,
        latency_ms=call.latency_ms,
        output_bytes=call.output_bytes,
        result_summary=_sanitize_mapping(call.result_summary),
        error_code=_clean(call.error_code),
        audit_id=_clean(call.audit_id),
        approval_id=_clean(call.approval_id),
    )


def to_audit_event_out(event: AuditEvent) -> AuditEventOut:
    return AuditEventOut(
        id=_clean_required(event.id),
        ts=event.ts,
        actor=_clean_required(event.actor),
        run_id=_clean(event.run_id),
        attempt_token=_clean(event.attempt_token),
        action=_clean_required(event.action),
        tool_name=_clean(event.tool_name),
        tool_version=_clean(event.tool_version),
        decision=_clean(event.decision),
        reason_code=_clean(event.reason_code),
        approval_id=_clean(event.approval_id),
        latency_ms=event.latency_ms,
        meta=_sanitize_meta(event.meta),
    )


def build_audit_router(*, repository: Any, service: RunService) -> APIRouter:
    router = APIRouter()

    @router.get("/runs/{run_id}/tool-calls", response_model=ToolCallHistoryListOut)
    def list_run_tool_calls(run_id: str) -> ToolCallHistoryListOut:
        canonical = canonical_run_id(run_id)
        service.get_run(canonical)
        calls = sorted(
            repository.list_tool_calls(run_id=canonical),
            key=lambda call: (call.step, call.id),
        )
        rule_cache: dict[str, PolicyRule | None] = {}
        items: list[ToolCallHistoryOut] = []
        for call in calls:
            rule_id = call.policy_rule_id
            if rule_id is not None and rule_id not in rule_cache:
                rule_cache[rule_id] = repository.get_policy_rule(rule_id)
            rule = rule_cache.get(rule_id) if rule_id is not None else None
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
            canonical = canonical_run_id(run_id)
            service.get_run(canonical)
        events = sorted(
            repository.list_audit_events(run_id=canonical),
            key=lambda event: (event.ts, event.id),
        )
        items = [to_audit_event_out(event) for event in events]
        return AuditListOut(items=items, count=len(items))

    return router


__all__ = [
    "AuditEventOut",
    "AuditListOut",
    "ToolCallHistoryListOut",
    "ToolCallHistoryOut",
    "build_audit_router",
    "canonical_run_id",
    "to_audit_event_out",
    "to_tool_call_history_out",
]
