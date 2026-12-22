"""M4-T09 approval list and decide API."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..mcp.contracts import ToolCall
from ..policy.approvals import Approval, ApprovalService

ApprovalStatusValue = Literal["pending", "approved", "denied", "expired", "stale"]


class ApprovalDecideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "deny"]
    actor: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("actor", "reason")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class ApprovalOut(BaseModel):
    id: str
    tool_call_id: str
    run_id: str
    attempt_token: str
    tool_name: str | None
    tool_version: str | None
    step: int | None
    arguments_summary: dict[str, Any]
    reason: str
    status: str
    expires_at: datetime
    decision: str | None
    decided_by: str | None
    decision_reason: str | None
    decided_at: datetime | None
    used_at: datetime | None
    used_by_tool_call_id: str | None


class ApprovalListOut(BaseModel):
    items: list[ApprovalOut]
    count: int


def to_approval_out(approval: Approval, call: ToolCall | None) -> ApprovalOut:
    return ApprovalOut(
        id=approval.id,
        tool_call_id=approval.tool_call_id,
        run_id=approval.run_id,
        attempt_token=approval.attempt_token,
        tool_name=call.tool_name if call is not None else None,
        tool_version=call.tool_version if call is not None else None,
        step=call.step if call is not None else None,
        arguments_summary=dict(call.args_summary) if call is not None else {},
        reason=approval.reason,
        status=approval.status,
        expires_at=approval.expires_at,
        decision=approval.decision,
        decided_by=approval.decided_by,
        decision_reason=approval.decision_reason,
        decided_at=approval.decided_at,
        used_at=approval.used_at,
        used_by_tool_call_id=approval.used_by_tool_call_id,
    )


def build_approvals_router(*, service: ApprovalService) -> APIRouter:
    router = APIRouter()

    @router.get("/approvals", response_model=ApprovalListOut)
    def list_approvals(
        status: ApprovalStatusValue | None = Query(default=None),
    ) -> ApprovalListOut:
        items = [
            to_approval_out(approval, service.get_tool_call(approval.tool_call_id))
            for approval in service.list_approvals(status=status)
        ]
        return ApprovalListOut(items=items, count=len(items))

    @router.post("/approvals/{approval_id}/decide", response_model=ApprovalOut)
    def decide_approval(
        approval_id: str, payload: ApprovalDecideRequest
    ) -> ApprovalOut:
        approval = service.decide(
            approval_id,
            decision=payload.decision,
            actor=payload.actor,
            reason=payload.reason,
        )
        return to_approval_out(
            approval, service.get_tool_call(approval.tool_call_id)
        )

    return router
