from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agent_platform.policy.contracts import PolicyRule
from agent_platform.policy.engine import (
    PolicyEvaluationError,
    evaluate_policy,
    evaluate_policy_fail_closed,
)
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
    conditions: dict | None = None,
) -> PolicyRule:
    return PolicyRule(
        id=rule_id,
        rule_version=rule_version,
        tool_name=tool_name,
        tool_version=tool_version,
        effect=effect,
        conditions={} if conditions is None else conditions,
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


TRUTH_TABLE = [
    pytest.param([], PolicyEffect.DENY, None, ReasonCode.TOOL_NOT_ALLOWED, id="no-rules"),
    pytest.param(
        [("allow", "allow", 100)],
        PolicyEffect.ALLOW,
        "allow",
        None,
        id="allow-only",
    ),
    pytest.param(
        [("deny", "deny", 100)],
        PolicyEffect.DENY,
        "deny",
        ReasonCode.TOOL_NOT_ALLOWED,
        id="deny-only",
    ),
    pytest.param(
        [("ask", "require_approval", 100)],
        PolicyEffect.REQUIRE_APPROVAL,
        "ask",
        ReasonCode.APPROVAL_REQUIRED,
        id="require-only",
    ),
    pytest.param(
        [("allow", "allow", 100), ("deny", "deny", 100)],
        PolicyEffect.DENY,
        "deny",
        ReasonCode.TOOL_NOT_ALLOWED,
        id="equal-deny-beats-allow",
    ),
    pytest.param(
        [("allow", "allow", 100), ("ask", "require_approval", 100)],
        PolicyEffect.REQUIRE_APPROVAL,
        "ask",
        ReasonCode.APPROVAL_REQUIRED,
        id="equal-require-beats-allow",
    ),
    pytest.param(
        [("deny", "deny", 100), ("ask", "require_approval", 100)],
        PolicyEffect.DENY,
        "deny",
        ReasonCode.TOOL_NOT_ALLOWED,
        id="equal-deny-beats-require",
    ),
    pytest.param(
        [
            ("allow", "allow", 100),
            ("deny", "deny", 100),
            ("ask", "require_approval", 100),
        ],
        PolicyEffect.DENY,
        "deny",
        ReasonCode.TOOL_NOT_ALLOWED,
        id="equal-all-three-deny-wins",
    ),
    pytest.param(
        [("allow", "allow", 200), ("deny", "deny", 100)],
        PolicyEffect.ALLOW,
        "allow",
        None,
        id="higher-allow-beats-lower-deny",
    ),
    pytest.param(
        [("deny", "deny", 200), ("allow", "allow", 100)],
        PolicyEffect.DENY,
        "deny",
        ReasonCode.TOOL_NOT_ALLOWED,
        id="higher-deny-beats-lower-allow",
    ),
    pytest.param(
        [("ask", "require_approval", 200), ("allow", "allow", 100)],
        PolicyEffect.REQUIRE_APPROVAL,
        "ask",
        ReasonCode.APPROVAL_REQUIRED,
        id="higher-require-beats-lower-allow",
    ),
    pytest.param(
        [("deny", "deny", 200), ("ask", "require_approval", 100)],
        PolicyEffect.DENY,
        "deny",
        ReasonCode.TOOL_NOT_ALLOWED,
        id="higher-deny-beats-lower-require",
    ),
    pytest.param(
        [
            ("allow", "allow", 300),
            ("deny", "deny", 200),
            ("ask", "require_approval", 100),
        ],
        PolicyEffect.ALLOW,
        "allow",
        None,
        id="highest-priority-allow-wins-regardless-of-effect",
    ),
    pytest.param(
        [
            ("allow", "allow", 100),
            ("deny", "deny", 150),
            ("ask", "require_approval", 200),
        ],
        PolicyEffect.REQUIRE_APPROVAL,
        "ask",
        ReasonCode.APPROVAL_REQUIRED,
        id="highest-require-wins-over-lower-deny",
    ),
    pytest.param(
        [("off", "allow", 100)],
        PolicyEffect.DENY,
        None,
        ReasonCode.TOOL_NOT_ALLOWED,
        id="disabled-rule-ignored",
    ),
]


@pytest.mark.parametrize(
    ("specs", "expected_effect", "expected_rule", "expected_reason"), TRUTH_TABLE
)
def test_evaluate_policy_truth_table_for_rule_combinations(
    specs, expected_effect, expected_rule, expected_reason
):
    rules = [
        rule(rule_id, effect=effect, priority=priority, enabled=rule_id != "off")
        for rule_id, effect, priority in specs
    ]
    decision = evaluate_policy(rules, "search_policy", "1.0.0")
    assert decision.effect is expected_effect
    assert decision.rule_id == expected_rule
    assert decision.reason_code is expected_reason
    if expected_rule is None:
        assert decision.rule_version is None
    else:
        assert decision.rule_version == 1


def test_evaluate_policy_equal_priority_same_effect_uses_higher_rule_version_then_id():
    rules = [
        rule("allow-v1", effect="allow", priority=100, rule_version=1),
        rule("allow-v3", effect="allow", priority=100, rule_version=3),
        rule("allow-v2", effect="allow", priority=100, rule_version=2),
    ]
    decision = evaluate_policy(rules, "search_policy", "1.0.0")
    assert decision.rule_id == "allow-v3" and decision.rule_version == 3

    same_version = [
        rule("b-rule", effect="allow", priority=100, rule_version=1),
        rule("a-rule", effect="allow", priority=100, rule_version=1),
    ]
    assert evaluate_policy(same_version, "search_policy", "1.0.0").rule_id == "a-rule"


def test_evaluate_policy_conditions_gate_matching_and_fall_through():
    risk_allow = rule(
        "risk-allow",
        effect="allow",
        priority=50,
        conditions={"risk_class": ["read_only", "read_write"]},
    )
    assert (
        evaluate_policy(
            [risk_allow], "search_policy", "1.0.0", risk_class="read_only"
        ).effect
        is PolicyEffect.ALLOW
    )
    assert (
        evaluate_policy(
            [risk_allow], "search_policy", "1.0.0", risk_class="dangerous"
        ).effect
        is PolicyEffect.DENY
    )
    assert evaluate_policy([risk_allow], "search_policy", "1.0.0").effect is PolicyEffect.DENY

    str_risk = rule(
        "str-risk",
        effect="allow",
        priority=100,
        conditions={"risk_class": "read_only"},
    )
    assert (
        evaluate_policy(
            [str_risk], "search_policy", "1.0.0", risk_class="read_only"
        ).rule_id
        == "str-risk"
    )

    args_rule = rule(
        "args",
        effect="allow",
        priority=100,
        conditions={
            "arg_keys": ["query"],
            "arg_equals": {"mode": "policy"},
            "arg_max_length": {"query": 10},
        },
    )
    match = evaluate_policy(
        [args_rule],
        "search_policy",
        "1.0.0",
        arguments={"query": "late fee", "mode": "policy"},
    )
    assert match.effect is PolicyEffect.ALLOW and match.rule_id == "args"
    for args in (
        {"mode": "policy"},
        {"query": "x" * 11, "mode": "policy"},
        {"query": "late fee", "mode": "other"},
        {"query": 5, "mode": "policy"},
        None,
    ):
        denied = evaluate_policy(
            [args_rule], "search_policy", "1.0.0", arguments=args
        )
        assert denied.effect is PolicyEffect.DENY and denied.rule_id is None

    # A false condition skips the rule; a lower-priority matching rule decides.
    fallthrough = [
        rule(
            "conditional-allow",
            effect="allow",
            priority=200,
            conditions={"arg_equals": {"mode": "policy"}},
        ),
        rule("fallback-allow", effect="allow", priority=100),
    ]
    assert (
        evaluate_policy(
            fallthrough,
            "search_policy",
            "1.0.0",
            arguments={"mode": "other"},
        ).rule_id
        == "fallback-allow"
    )
    assert (
        evaluate_policy(
            fallthrough,
            "search_policy",
            "1.0.0",
            arguments={"mode": "policy"},
        ).rule_id
        == "conditional-allow"
    )

    # JSON-aware equality: true must not equal 1.
    json_equal = rule(
        "json-equal",
        effect="allow",
        priority=100,
        conditions={"arg_equals": {"flag": True}},
    )
    assert (
        evaluate_policy(
            [json_equal], "search_policy", "1.0.0", arguments={"flag": 1}
        ).effect
        is PolicyEffect.DENY
    )


@pytest.mark.parametrize(
    "bad_conditions",
    [
        {"unknown_key": True},
        {"arg_keys": "query"},
        {"arg_keys": [""]},
        {"risk_class": 5},
        {"risk_class": []},
        {"arg_max_length": {"query": -1}},
        {"arg_max_length": {"query": True}},
        {"arg_equals": []},
        {"arg_equals": {"query": float("nan")}},
        "not-a-dict",
    ],
)
def test_evaluate_policy_malformed_conditions_fail_closed(bad_conditions):
    bad = rule("bad", effect="allow", conditions=bad_conditions)
    with pytest.raises(PolicyEvaluationError):
        evaluate_policy(
            [bad],
            "search_policy",
            "1.0.0",
            arguments={"query": "x"},
            risk_class="read_only",
        )
    decision = evaluate_policy_fail_closed(
        [bad],
        "search_policy",
        "1.0.0",
        arguments={"query": "x"},
        risk_class="read_only",
    )
    assert decision.effect is PolicyEffect.DENY
    assert decision.reason_code is ReasonCode.POLICY_UNAVAILABLE
    assert decision.rule_id is None and decision.rule_version is None


def test_evaluate_policy_invalid_effect_fails_closed_but_other_scope_ignored():
    valid = rule("allow", effect="allow", priority=10)
    bad = rule("bad-effect", effect="allow_all", priority=100)
    with pytest.raises(PolicyEvaluationError):
        evaluate_policy([valid, bad], "search_policy", "1.0.0")
    decision = evaluate_policy_fail_closed([valid, bad], "search_policy", "1.0.0")
    assert decision.effect is PolicyEffect.DENY
    assert decision.reason_code is ReasonCode.POLICY_UNAVAILABLE
    assert decision.rule_id is None

    other_scope = rule(
        "other-bad",
        effect="allow_all",
        priority=100,
        tool_name="other_tool",
    )
    unrelated_version = rule(
        "version-bad",
        effect="allow_all",
        priority=100,
        tool_version="9.9.9",
    )
    decision = evaluate_policy(
        [valid, other_scope, unrelated_version], "search_policy", "1.0.0"
    )
    assert decision.effect is PolicyEffect.ALLOW and decision.rule_id == "allow"
