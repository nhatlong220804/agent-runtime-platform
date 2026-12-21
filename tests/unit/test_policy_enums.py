from __future__ import annotations

from agent_platform.policy.enums import (
    APPROVAL_TRANSITIONS,
    BUDGET_COUNTER_FIELDS,
    BUDGET_LIMIT_FIELDS,
    BUDGET_USAGE_FIELDS,
    POLICY_ORDER,
    ApprovalDecision,
    ApprovalStatus,
    BudgetField,
    PolicyEffect,
    PolicyStage,
    ReasonCode,
    ToolCallStatus,
    can_decide_approval,
    can_transition_approval,
)


def test_policy_effect_and_reason_code_values_match_design_contract():
    assert {effect.value for effect in PolicyEffect} == {
        "allow",
        "deny",
        "require_approval",
    }
    assert {code.value for code in ReasonCode} == {
        "tool_unknown",
        "version_unknown",
        "schema_invalid",
        "args_too_large",
        "attempt_not_owner",
        "replay_rejected",
        "run_not_running",
        "tool_not_allowed",
        "approval_required",
        "approval_expired",
        "approval_replayed",
        "approval_stale",
        "decision_conflict",
        "budget_exceeded",
        "rate_limited",
        "timeout",
        "server_unavailable",
        "malformed_reply",
        "result_invalid",
        "policy_unavailable",
        "tool_gateway_disabled",
    }
    assert str(ReasonCode.TOOL_UNKNOWN) == "tool_unknown"
    assert ReasonCode("approval_stale") is ReasonCode.APPROVAL_STALE


def test_policy_order_matches_design_evaluation_table():
    expected = [
        (
            1,
            "RESOLVE_TOOL",
            "resolve_tool_from_registry_and_verify_schema_hash",
            ("tool_unknown", "version_unknown"),
            "deny_no_provider_call",
            True,
        ),
        (
            2,
            "VALIDATE_ARGUMENTS",
            "validate_arguments_against_input_schema_and_size_cap",
            ("schema_invalid", "args_too_large"),
            "deny_no_provider_call",
            True,
        ),
        (
            3,
            "AUTHENTICATE_OWNERSHIP",
            "run_running_attempt_token_matches_and_step_not_replayed",
            ("attempt_not_owner", "replay_rejected"),
            "deny_or_409_no_provider_call",
            True,
        ),
        (
            4,
            "MATCH_POLICY_RULE",
            "first_matching_policy_rule_deny_wins_at_equal_priority",
            ("tool_not_allowed",),
            "deny_no_provider_call",
            True,
        ),
        (
            5,
            "REQUIRE_APPROVAL",
            "require_approval_creates_approval_suspends_run_emits_event",
            ("approval_required",),
            "pause_run_blocked",
            True,
        ),
        (
            6,
            "CHECK_APPROVAL_VALIDITY",
            "approval_approved_unexpired_unused_matches_attempt_token",
            ("approval_expired", "approval_replayed", "approval_stale"),
            "deny_no_provider_call",
            True,
        ),
        (
            7,
            "CHECK_BUDGETS",
            "budgets_tool_timeout_output_cap_run_tokens_cost_rate_limit",
            ("budget_exceeded", "timeout", "rate_limited"),
            "deny_or_terminate_bounded",
            True,
        ),
        (
            8,
            "INVOKE_TOOL",
            "invoke_via_single_mcp_adapter_with_timeout_and_stream_cap",
            ("server_unavailable", "malformed_reply", "timeout"),
            "typed_failure",
            True,
        ),
        (
            9,
            "VALIDATE_RESULT",
            "validate_result_envelope_truncate_redact_persist_summary",
            ("result_invalid",),
            "fail_call_not_run",
            True,
        ),
        (
            10,
            "FAIL_CLOSED_ON_POLICY_ERROR",
            "policy_service_error_before_privileged_action",
            ("policy_unavailable",),
            "fail_closed",
            True,
        ),
    ]
    actual = [
        (
            spec.order,
            spec.stage.name,
            spec.check,
            tuple(code.value for code in spec.reason_codes),
            spec.fail_behaviour,
            spec.audited,
        )
        for spec in POLICY_ORDER
    ]
    assert actual == expected
    assert [spec.order for spec in POLICY_ORDER] == list(range(1, 11))
    assert [spec.stage for spec in POLICY_ORDER] == sorted(PolicyStage)
    assert all(int(spec.stage) == spec.order for spec in POLICY_ORDER)


def test_approval_states_decisions_and_transition_guards():
    assert {status.value for status in ApprovalStatus} == {
        "pending",
        "approved",
        "denied",
        "expired",
        "stale",
    }
    assert {decision.value for decision in ApprovalDecision} == {"approve", "deny"}
    assert APPROVAL_TRANSITIONS[ApprovalStatus.PENDING] == frozenset(
        {
            ApprovalStatus.APPROVED,
            ApprovalStatus.DENIED,
            ApprovalStatus.EXPIRED,
            ApprovalStatus.STALE,
        }
    )
    assert APPROVAL_TRANSITIONS[ApprovalStatus.APPROVED] == frozenset(
        {ApprovalStatus.EXPIRED, ApprovalStatus.STALE}
    )
    for terminal in (ApprovalStatus.DENIED, ApprovalStatus.EXPIRED, ApprovalStatus.STALE):
        assert APPROVAL_TRANSITIONS[terminal] == frozenset()

    assert can_decide_approval(ApprovalStatus.PENDING) is True
    assert can_decide_approval(ApprovalStatus.APPROVED) is False
    assert can_decide_approval(ApprovalStatus.DENIED) is False
    assert can_transition_approval(ApprovalStatus.PENDING, ApprovalStatus.APPROVED)
    assert not can_transition_approval(ApprovalStatus.PENDING, ApprovalStatus.PENDING)
    assert not can_transition_approval(ApprovalStatus.DENIED, ApprovalStatus.APPROVED)
    assert not can_transition_approval(ApprovalStatus.APPROVED, ApprovalStatus.DENIED)
    assert can_transition_approval(ApprovalStatus.APPROVED, ApprovalStatus.STALE)


def test_budget_fields_match_run_budgets_data_contract():
    assert tuple(field.value for field in BudgetField) == (
        "tokens_in_limit",
        "tokens_out_limit",
        "cost_limit_usd",
        "tokens_in_used",
        "tokens_out_used",
        "cost_used_usd",
        "overruns",
    )
    assert BUDGET_LIMIT_FIELDS == frozenset(
        {
            BudgetField.TOKENS_IN_LIMIT,
            BudgetField.TOKENS_OUT_LIMIT,
            BudgetField.COST_LIMIT_USD,
        }
    )
    assert BUDGET_USAGE_FIELDS == frozenset(
        {
            BudgetField.TOKENS_IN_USED,
            BudgetField.TOKENS_OUT_USED,
            BudgetField.COST_USED_USD,
        }
    )
    assert BUDGET_COUNTER_FIELDS == frozenset(BudgetField)
    assert BUDGET_LIMIT_FIELDS.isdisjoint(BUDGET_USAGE_FIELDS)


def test_tool_call_status_values_match_design_data_contract():
    assert tuple(status.value for status in ToolCallStatus) == (
        "requested",
        "awaiting_approval",
        "denied",
        "running",
        "succeeded",
        "failed",
        "timeout",
        "denied_by_policy",
        "budget_exceeded",
    )


def test_policy_metadata_exports_are_consistent():
    from agent_platform.policy import enums

    assert enums.POLICY_ORDER is POLICY_ORDER
    assert enums.ReasonCode is ReasonCode
    assert enums.ApprovalStatus is ApprovalStatus
    assert enums.BudgetField is BudgetField
    assert "policy_order" in enums.__doc__.lower()
