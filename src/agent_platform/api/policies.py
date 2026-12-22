"""M4-T07 policy admin API: create rules and version edits by superseding."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..policy.conditions import validate_conditions
from ..policy.contracts import PolicyRule
from ..policy.service import MAX_PRIORITY, MIN_PRIORITY, PolicyService


class PolicyScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=100)
    version: str | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("tool", "version")
    @classmethod
    def reject_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


class PolicyRuleCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: PolicyScope
    effect: Literal["allow", "deny", "require_approval"]
    conditions: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(ge=MIN_PRIORITY, le=MAX_PRIORITY)
    enabled: bool = True
    actor: str = Field(default="admin", min_length=1, max_length=128)

    @field_validator("conditions")
    @classmethod
    def validate_conditions_field(cls, value: dict[str, Any]) -> dict[str, Any]:
        validate_conditions(value)
        return value

    @field_validator("actor")
    @classmethod
    def validate_actor_field(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("actor must not be blank")
        return value


class PolicyRuleUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    effect: Literal["allow", "deny", "require_approval"] | None = None
    conditions: dict[str, Any] | None = None
    priority: int | None = Field(default=None, ge=MIN_PRIORITY, le=MAX_PRIORITY)
    actor: str = Field(default="admin", min_length=1, max_length=128)

    @field_validator("conditions")
    @classmethod
    def validate_conditions_field(
        cls, value: dict[str, Any] | None
    ) -> dict[str, Any] | None:
        if value is not None:
            validate_conditions(value)
        return value

    @field_validator("actor")
    @classmethod
    def validate_actor_field(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("actor must not be blank")
        return value


class PolicyRuleOut(BaseModel):
    id: str
    rule_version: int
    tool_name: str
    tool_version: str | None
    effect: str
    conditions: dict[str, Any]
    priority: int
    enabled: bool
    created_at: datetime
    created_by: str


def to_policy_rule_out(rule: PolicyRule) -> PolicyRuleOut:
    return PolicyRuleOut(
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


def build_policies_router(*, service: PolicyService) -> APIRouter:
    router = APIRouter()

    @router.post("/policies", response_model=PolicyRuleOut, status_code=201)
    def create_policy(payload: PolicyRuleCreateRequest) -> PolicyRuleOut:
        rule = service.create_rule(
            tool_name=payload.scope.tool,
            tool_version=payload.scope.version,
            effect=payload.effect,
            conditions=payload.conditions,
            priority=payload.priority,
            enabled=payload.enabled,
            actor=payload.actor,
        )
        return to_policy_rule_out(rule)

    @router.patch("/policies/{rule_id}", response_model=PolicyRuleOut)
    def update_policy(
        rule_id: str, payload: PolicyRuleUpdateRequest
    ) -> PolicyRuleOut:
        rule = service.update_rule(
            rule_id,
            enabled=payload.enabled,
            effect=payload.effect,
            conditions=payload.conditions,
            priority=payload.priority,
            actor=payload.actor,
        )
        return to_policy_rule_out(rule)

    return router
