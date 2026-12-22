"""Policy evaluation service with fail-closed lookup and versioned admin mutations (M4-T07)."""

from __future__ import annotations

import copy
import logging
import uuid
from typing import Any

from ..domain.clock import Clock, SystemClock
from ..domain.errors import InvalidRequest, PolicyRuleNotFound
from .conditions import PolicyEvaluationError, validate_conditions
from .contracts import PolicyRule
from .engine import (
    PolicyDecision,
    evaluate_policy,
    fail_closed_decision,
)
from .enums import PolicyEffect

logger = logging.getLogger(__name__)

MIN_PRIORITY = -1_000_000
MAX_PRIORITY = 1_000_000
VALID_EFFECTS = frozenset(effect.value for effect in PolicyEffect)


class PolicyService:
    def __init__(self, repository: Any, clock: Clock | None = None) -> None:
        self.repo = repository
        self.clock = clock or SystemClock()

    def evaluate(
        self,
        *,
        tool_name: str,
        tool_version: str | None,
        arguments: dict[str, Any] | None = None,
        risk_class: str | None = None,
    ) -> PolicyDecision:
        """Unknown tool/version/default deny as usual; lookup or evaluation errors fail closed."""
        try:
            rules = self.repo.list_policy_rules(enabled=True, tool_name=tool_name)
            return evaluate_policy(
                rules,
                tool_name,
                tool_version,
                arguments=arguments,
                risk_class=risk_class,
            )
        except Exception as exc:
            logger.warning(
                "policy evaluation failed closed",
                extra={
                    "event": "policy_unavailable",
                    "tool_name": str(tool_name)[:100],
                    "error_type": type(exc).__name__,
                },
            )
            return fail_closed_decision()

    def _validate_scope(
        self, tool_name: Any, tool_version: Any
    ) -> tuple[str, str | None]:
        if not isinstance(tool_name, str) or not tool_name.strip() or len(tool_name) > 100:
            raise InvalidRequest(
                "tool_name must be a non-empty string of at most 100 characters"
            )
        if tool_version is not None and (
            not isinstance(tool_version, str)
            or not tool_version.strip()
            or len(tool_version) > 64
        ):
            raise InvalidRequest(
                "tool_version must be null or a non-empty string of at most 64 characters"
            )
        return tool_name.strip(), (
            None if tool_version is None else tool_version.strip()
        )

    def _validate_effect(self, effect: Any) -> str:
        if not isinstance(effect, str) or effect not in VALID_EFFECTS:
            raise InvalidRequest(
                "effect must be one of 'allow', 'deny', 'require_approval'"
            )
        return effect

    def _validate_conditions(self, conditions: Any) -> dict[str, Any]:
        try:
            validated = validate_conditions(conditions)
        except PolicyEvaluationError as exc:
            raise InvalidRequest(str(exc)) from exc
        return copy.deepcopy(validated)

    def _validate_priority(self, priority: Any) -> int:
        if (
            isinstance(priority, bool)
            or not isinstance(priority, int)
            or not MIN_PRIORITY <= priority <= MAX_PRIORITY
        ):
            raise InvalidRequest(
                f"priority must be an integer between {MIN_PRIORITY} and {MAX_PRIORITY}"
            )
        return priority

    def _validate_enabled(self, enabled: Any) -> bool:
        if not isinstance(enabled, bool):
            raise InvalidRequest("enabled must be a boolean")
        return enabled

    def _validate_actor(self, actor: Any) -> str:
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 128:
            raise InvalidRequest(
                "actor must be a non-empty string of at most 128 characters"
            )
        return actor.strip()

    def _next_scope_version(self, tool_name: str, tool_version: str | None) -> int:
        existing = self.repo.list_policy_rules(tool_name=tool_name)
        versions = [
            rule.rule_version
            for rule in existing
            if rule.tool_version == tool_version
        ]
        return max(versions, default=0) + 1

    def create_rule(
        self,
        *,
        tool_name: str,
        tool_version: str | None,
        effect: str,
        conditions: dict[str, Any],
        priority: int,
        enabled: bool,
        actor: str,
    ) -> PolicyRule:
        tool_name, tool_version = self._validate_scope(tool_name, tool_version)
        effect = self._validate_effect(effect)
        validated_conditions = self._validate_conditions(conditions)
        priority = self._validate_priority(priority)
        enabled = self._validate_enabled(enabled)
        actor = self._validate_actor(actor)
        rule = PolicyRule(
            id=str(uuid.uuid4()),
            rule_version=self._next_scope_version(tool_name, tool_version),
            tool_name=tool_name,
            tool_version=tool_version,
            effect=effect,
            conditions=validated_conditions,
            priority=priority,
            enabled=enabled,
            created_at=self.clock.now(),
            created_by=actor,
        )
        return self.repo.create_policy_rule(rule)

    def update_rule(
        self,
        rule_id: str,
        *,
        enabled: bool | None = None,
        effect: str | None = None,
        conditions: dict[str, Any] | None = None,
        priority: int | None = None,
        actor: str = "admin",
    ) -> PolicyRule:
        current = self.repo.get_policy_rule(rule_id)
        if current is None:
            raise PolicyRuleNotFound(f"policy rule {rule_id} not found")
        new_enabled = (
            current.enabled if enabled is None else self._validate_enabled(enabled)
        )
        new_effect = (
            current.effect if effect is None else self._validate_effect(effect)
        )
        new_conditions = (
            copy.deepcopy(current.conditions)
            if conditions is None
            else self._validate_conditions(conditions)
        )
        new_priority = (
            current.priority if priority is None else self._validate_priority(priority)
        )
        actor = self._validate_actor(actor)
        if (
            new_enabled,
            new_effect,
            new_conditions,
            new_priority,
        ) == (
            current.enabled,
            current.effect,
            current.conditions,
            current.priority,
        ):
            return current
        new_rule = PolicyRule(
            id=str(uuid.uuid4()),
            rule_version=max(
                self._next_scope_version(current.tool_name, current.tool_version),
                current.rule_version + 1,
            ),
            tool_name=current.tool_name,
            tool_version=current.tool_version,
            effect=new_effect,
            conditions=new_conditions,
            priority=new_priority,
            enabled=new_enabled,
            created_at=self.clock.now(),
            created_by=actor,
        )
        return self.repo.supersede_policy_rule(current.id, new_rule)


__all__ = ["PolicyService"]
