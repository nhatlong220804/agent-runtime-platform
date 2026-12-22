"""Deterministic policy evaluator (M4-T07).

Evaluation is first-match after a total deterministic order:

1. Only enabled rules for the resolved tool name (and matching nullable tool version) are
   considered.
2. A rule matches when all of its conditions hold (see ``conditions.py``).
3. Among matching rules: higher ``priority`` first; at equal priority the more restrictive
   effect wins (``deny`` > ``require_approval`` > ``allow``); then higher ``rule_version``;
   then lexicographic rule id.
4. No matching rule is deny-by-default (``tool_not_allowed``).
5. Malformed rules in scope raise ``PolicyEvaluationError``; ``evaluate_policy_fail_closed``
   and the policy service turn that (or a repository failure) into a ``policy_unavailable``
   deny so a broken policy service can never authorize a privileged action.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .conditions import PolicyEvaluationError, conditions_match
from .contracts import PolicyRule
from .enums import PolicyEffect, ReasonCode

_EFFECT_RANK = {
    PolicyEffect.DENY: 0,
    PolicyEffect.REQUIRE_APPROVAL: 1,
    PolicyEffect.ALLOW: 2,
}
_EFFECT_REASON = {
    PolicyEffect.ALLOW: None,
    PolicyEffect.DENY: ReasonCode.TOOL_NOT_ALLOWED,
    PolicyEffect.REQUIRE_APPROVAL: ReasonCode.APPROVAL_REQUIRED,
}


@dataclass(frozen=True)
class PolicyDecision:
    effect: PolicyEffect
    rule_id: str | None
    rule_version: int | None
    reason_code: ReasonCode | None


def fail_closed_decision() -> PolicyDecision:
    return PolicyDecision(
        effect=PolicyEffect.DENY,
        rule_id=None,
        rule_version=None,
        reason_code=ReasonCode.POLICY_UNAVAILABLE,
    )


def evaluate_policy(
    rules: list[PolicyRule],
    tool_name: str,
    tool_version: str | None,
    *,
    arguments: dict[str, Any] | None = None,
    risk_class: str | None = None,
) -> PolicyDecision:
    """Evaluate enabled rules in scope; raise PolicyEvaluationError on malformed rules."""
    candidates: list[tuple[PolicyRule, PolicyEffect]] = []
    for rule in rules:
        if not rule.enabled or rule.tool_name != tool_name:
            continue
        if rule.tool_version is not None and rule.tool_version != tool_version:
            continue
        try:
            effect = PolicyEffect(rule.effect)
        except ValueError as exc:
            raise PolicyEvaluationError("invalid policy effect") from exc
        if conditions_match(
            rule.conditions, arguments=arguments, risk_class=risk_class
        ):
            candidates.append((rule, effect))

    if not candidates:
        return PolicyDecision(
            effect=PolicyEffect.DENY,
            rule_id=None,
            rule_version=None,
            reason_code=ReasonCode.TOOL_NOT_ALLOWED,
        )
    ordered = sorted(
        candidates,
        key=lambda pair: (
            -pair[0].priority,
            _EFFECT_RANK[pair[1]],
            -pair[0].rule_version,
            pair[0].id,
        ),
    )
    chosen, effect = ordered[0]
    return PolicyDecision(
        effect=effect,
        rule_id=chosen.id,
        rule_version=chosen.rule_version,
        reason_code=_EFFECT_REASON[effect],
    )


def evaluate_policy_fail_closed(
    rules: list[PolicyRule],
    tool_name: str,
    tool_version: str | None,
    *,
    arguments: dict[str, Any] | None = None,
    risk_class: str | None = None,
) -> PolicyDecision:
    """Never raise: any evaluation error becomes a fail-closed ``policy_unavailable`` deny."""
    try:
        return evaluate_policy(
            rules,
            tool_name,
            tool_version,
            arguments=arguments,
            risk_class=risk_class,
        )
    except Exception:
        return fail_closed_decision()


__all__ = [
    "PolicyDecision",
    "PolicyEvaluationError",
    "evaluate_policy",
    "evaluate_policy_fail_closed",
    "fail_closed_decision",
]
