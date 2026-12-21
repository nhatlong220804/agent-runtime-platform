from __future__ import annotations

from datetime import UTC, datetime

from agent_platform.policy.engine import evaluate_policy

from agent_platform.policy.contracts import PolicyRule
from agent_platform.policy.enums import PolicyEffect, ReasonCode


def rule(
    rule_id: str,
    *,
    effect: str,
    priority: int = 100,
    tool_name: str = "search_policy",
    tool_version: str | None = "1.0.0",
    rule_version: int = 1,
    enabled: bool = True,
) -> PolicyRule:
    return PolicyRule(
        id=rule_id,
        rule_version=rule_version,
        tool_name=tool_name,
        tool_version=tool_version,
        effect=effect,
        conditions={},
        priority=priority,
        enabled=enabled,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        created_by="admin",
    )


def test_evaluate_policy_defaults_to_deny_when_no_rule_matches():
    decision = evaluate_policy([], "search_policy", "1.0.0")
    assert decision.effect is PolicyEffect.DENY
    assert decision.reason_code is ReasonCode.TOOL_NOT_ALLOWED
    assert decision.rule_id is None and decision.rule_version is None

    other_tool = evaluate_policy(
        [rule("r1", effect="allow")], "query_sql", "1.0.0"
    )
    assert other_tool.effect is PolicyEffect.DENY and other_tool.rule_id is None
    disabled = evaluate_policy(
        [rule("r2", effect="allow", enabled=False)], "search_policy", "1.0.0"
    )
    assert disabled.effect is PolicyEffect.DENY and disabled.rule_id is None
    wrong_version = evaluate_policy(
        [rule("r3", effect="allow", tool_version="2.0.0")],
        "search_policy",
        "1.0.0",
    )
    assert wrong_version.effect is PolicyEffect.DENY and wrong_version.rule_id is None


def test_evaluate_policy_higher_priority_first_and_deny_wins_equal_priority():
    rules = [
        rule("allow-low", effect="allow", priority=10),
        rule("deny-high", effect="deny", priority=50),
    ]
    deny = evaluate_policy(rules, "search_policy", "1.0.0")
    assert deny.effect is PolicyEffect.DENY
    assert deny.reason_code is ReasonCode.TOOL_NOT_ALLOWED
    assert deny.rule_id == "deny-high" and deny.rule_version == 1

    higher_allow = [
        rule("allow-high", effect="allow", priority=100),
        rule("deny-low", effect="deny", priority=50),
    ]
    allow = evaluate_policy(higher_allow, "search_policy", "1.0.0")
    assert allow.effect is PolicyEffect.ALLOW
    assert allow.reason_code is None
    assert allow.rule_id == "allow-high"

    equal_priority = [
        rule("allow-equal", effect="allow", priority=100, rule_version=3),
        rule("deny-equal", effect="deny", priority=100, rule_version=2),
    ]
    deny_equal = evaluate_policy(equal_priority, "search_policy", "1.0.0")
    assert deny_equal.effect is PolicyEffect.DENY
    assert deny_equal.rule_id == "deny-equal"


def test_evaluate_policy_supports_wildcard_version_and_require_approval():
    wildcard = [rule("allow-any", effect="allow", tool_version=None)]
    decision = evaluate_policy(wildcard, "search_policy", "9.0.0")
    assert decision.effect is PolicyEffect.ALLOW and decision.rule_id == "allow-any"

    approval = evaluate_policy(
        [rule("ask", effect="require_approval")], "search_policy", "1.0.0"
    )
    assert approval.effect is PolicyEffect.REQUIRE_APPROVAL
    assert approval.reason_code is ReasonCode.APPROVAL_REQUIRED
    assert approval.rule_id == "ask"
