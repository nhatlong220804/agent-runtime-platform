"""Deterministic policy evaluator (M4-T05 foundation; expanded by M4-T07)."""

from __future__ import annotations

from dataclasses import dataclass

from .contracts import PolicyRule
from .enums import PolicyEffect, ReasonCode


@dataclass(frozen=True)
class PolicyDecision:
    effect: PolicyEffect
    rule_id: str | None
    rule_version: int | None
    reason_code: ReasonCode | None


def evaluate_policy(
    rules: list[PolicyRule], tool_name: str, tool_version: str | None
) -> PolicyDecision:
    """Deterministic first-match evaluation: priority first, deny beats allow on ties.

    Deny-by-default when no enabled rule matches. Full condition handling, approval pause and
    fail-closed fault injection are completed in M4-T07.
    """
    matching = [
        rule
        for rule in rules
        if rule.enabled
        and rule.tool_name == tool_name
        and (rule.tool_version is None or rule.tool_version == tool_version)
    ]
    if not matching:
        return PolicyDecision(
            effect=PolicyEffect.DENY,
            rule_id=None,
            rule_version=None,
            reason_code=ReasonCode.TOOL_NOT_ALLOWED,
        )
    ordered = sorted(
        matching,
        key=lambda rule: (
            -rule.priority,
            0 if rule.effect == PolicyEffect.DENY else 1,
            -rule.rule_version,
            rule.id,
        ),
    )
    chosen = ordered[0]
    try:
        effect = PolicyEffect(chosen.effect)
    except ValueError:
        return PolicyDecision(
            effect=PolicyEffect.DENY,
            rule_id=chosen.id,
            rule_version=chosen.rule_version,
            reason_code=ReasonCode.TOOL_NOT_ALLOWED,
        )
    reason = {
        PolicyEffect.ALLOW: None,
        PolicyEffect.DENY: ReasonCode.TOOL_NOT_ALLOWED,
        PolicyEffect.REQUIRE_APPROVAL: ReasonCode.APPROVAL_REQUIRED,
    }[effect]
    return PolicyDecision(
        effect=effect,
        rule_id=chosen.id,
        rule_version=chosen.rule_version,
        reason_code=reason,
    )
