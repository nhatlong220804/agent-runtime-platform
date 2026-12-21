"""M4-T01 locked enums and the deterministic policy_order table.

Single source of truth for policy effects, reason codes, the ten-stage evaluation order,
approval states/decisions, tool-call statuses and run-budget fields from
docs/design/004-mcp-gateway-policy.md. Later M4 tasks import these values instead of
re-declaring strings.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum, StrEnum


class PolicyEffect(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    REQUIRE_APPROVAL = "require_approval"


class ReasonCode(StrEnum):
    TOOL_UNKNOWN = "tool_unknown"
    VERSION_UNKNOWN = "version_unknown"
    SCHEMA_INVALID = "schema_invalid"
    ARGS_TOO_LARGE = "args_too_large"
    ATTEMPT_NOT_OWNER = "attempt_not_owner"
    REPLAY_REJECTED = "replay_rejected"
    RUN_NOT_RUNNING = "run_not_running"
    TOOL_NOT_ALLOWED = "tool_not_allowed"
    APPROVAL_REQUIRED = "approval_required"
    APPROVAL_EXPIRED = "approval_expired"
    APPROVAL_REPLAYED = "approval_replayed"
    APPROVAL_STALE = "approval_stale"
    DECISION_CONFLICT = "decision_conflict"
    BUDGET_EXCEEDED = "budget_exceeded"
    RATE_LIMITED = "rate_limited"
    TIMEOUT = "timeout"
    SERVER_UNAVAILABLE = "server_unavailable"
    MALFORMED_REPLY = "malformed_reply"
    RESULT_INVALID = "result_invalid"
    POLICY_UNAVAILABLE = "policy_unavailable"
    TOOL_GATEWAY_DISABLED = "tool_gateway_disabled"


class PolicyStage(IntEnum):
    RESOLVE_TOOL = 1
    VALIDATE_ARGUMENTS = 2
    AUTHENTICATE_OWNERSHIP = 3
    MATCH_POLICY_RULE = 4
    REQUIRE_APPROVAL = 5
    CHECK_APPROVAL_VALIDITY = 6
    CHECK_BUDGETS = 7
    INVOKE_TOOL = 8
    VALIDATE_RESULT = 9
    FAIL_CLOSED_ON_POLICY_ERROR = 10


@dataclass(frozen=True)
class PolicyStageSpec:
    order: int
    stage: PolicyStage
    check: str
    reason_codes: tuple[ReasonCode, ...]
    fail_behaviour: str
    audited: bool = True


POLICY_ORDER: tuple[PolicyStageSpec, ...] = (
    PolicyStageSpec(
        order=1,
        stage=PolicyStage.RESOLVE_TOOL,
        check="resolve_tool_from_registry_and_verify_schema_hash",
        reason_codes=(ReasonCode.TOOL_UNKNOWN, ReasonCode.VERSION_UNKNOWN),
        fail_behaviour="deny_no_provider_call",
    ),
    PolicyStageSpec(
        order=2,
        stage=PolicyStage.VALIDATE_ARGUMENTS,
        check="validate_arguments_against_input_schema_and_size_cap",
        reason_codes=(ReasonCode.SCHEMA_INVALID, ReasonCode.ARGS_TOO_LARGE),
        fail_behaviour="deny_no_provider_call",
    ),
    PolicyStageSpec(
        order=3,
        stage=PolicyStage.AUTHENTICATE_OWNERSHIP,
        check="run_running_attempt_token_matches_and_step_not_replayed",
        reason_codes=(ReasonCode.ATTEMPT_NOT_OWNER, ReasonCode.REPLAY_REJECTED),
        fail_behaviour="deny_or_409_no_provider_call",
    ),
    PolicyStageSpec(
        order=4,
        stage=PolicyStage.MATCH_POLICY_RULE,
        check="first_matching_policy_rule_deny_wins_at_equal_priority",
        reason_codes=(ReasonCode.TOOL_NOT_ALLOWED,),
        fail_behaviour="deny_no_provider_call",
    ),
    PolicyStageSpec(
        order=5,
        stage=PolicyStage.REQUIRE_APPROVAL,
        check="require_approval_creates_approval_suspends_run_emits_event",
        reason_codes=(ReasonCode.APPROVAL_REQUIRED,),
        fail_behaviour="pause_run_blocked",
    ),
    PolicyStageSpec(
        order=6,
        stage=PolicyStage.CHECK_APPROVAL_VALIDITY,
        check="approval_approved_unexpired_unused_matches_attempt_token",
        reason_codes=(
            ReasonCode.APPROVAL_EXPIRED,
            ReasonCode.APPROVAL_REPLAYED,
            ReasonCode.APPROVAL_STALE,
        ),
        fail_behaviour="deny_no_provider_call",
    ),
    PolicyStageSpec(
        order=7,
        stage=PolicyStage.CHECK_BUDGETS,
        check="budgets_tool_timeout_output_cap_run_tokens_cost_rate_limit",
        reason_codes=(
            ReasonCode.BUDGET_EXCEEDED,
            ReasonCode.TIMEOUT,
            ReasonCode.RATE_LIMITED,
        ),
        fail_behaviour="deny_or_terminate_bounded",
    ),
    PolicyStageSpec(
        order=8,
        stage=PolicyStage.INVOKE_TOOL,
        check="invoke_via_single_mcp_adapter_with_timeout_and_stream_cap",
        reason_codes=(
            ReasonCode.SERVER_UNAVAILABLE,
            ReasonCode.MALFORMED_REPLY,
            ReasonCode.TIMEOUT,
        ),
        fail_behaviour="typed_failure",
    ),
    PolicyStageSpec(
        order=9,
        stage=PolicyStage.VALIDATE_RESULT,
        check="validate_result_envelope_truncate_redact_persist_summary",
        reason_codes=(ReasonCode.RESULT_INVALID,),
        fail_behaviour="fail_call_not_run",
    ),
    PolicyStageSpec(
        order=10,
        stage=PolicyStage.FAIL_CLOSED_ON_POLICY_ERROR,
        check="policy_service_error_before_privileged_action",
        reason_codes=(ReasonCode.POLICY_UNAVAILABLE,),
        fail_behaviour="fail_closed",
    ),
)

POLICY_ORDER_BY_STAGE: dict[PolicyStage, PolicyStageSpec] = {
    spec.stage: spec for spec in POLICY_ORDER
}


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"
    STALE = "stale"


class ApprovalDecision(StrEnum):
    APPROVE = "approve"
    DENY = "deny"


APPROVAL_TRANSITIONS: dict[ApprovalStatus, frozenset[ApprovalStatus]] = {
    ApprovalStatus.PENDING: frozenset(
        {
            ApprovalStatus.APPROVED,
            ApprovalStatus.DENIED,
            ApprovalStatus.EXPIRED,
            ApprovalStatus.STALE,
        }
    ),
    ApprovalStatus.APPROVED: frozenset(
        {ApprovalStatus.EXPIRED, ApprovalStatus.STALE}
    ),
    ApprovalStatus.DENIED: frozenset(),
    ApprovalStatus.EXPIRED: frozenset(),
    ApprovalStatus.STALE: frozenset(),
}


def can_transition_approval(from_status: ApprovalStatus, to_status: ApprovalStatus) -> bool:
    return to_status in APPROVAL_TRANSITIONS.get(from_status, frozenset())


def can_decide_approval(status: ApprovalStatus) -> bool:
    """A decision is only accepted once, while the approval is still pending."""
    return status is ApprovalStatus.PENDING


class ToolCallStatus(StrEnum):
    REQUESTED = "requested"
    AWAITING_APPROVAL = "awaiting_approval"
    DENIED = "denied"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMEOUT = "timeout"
    DENIED_BY_POLICY = "denied_by_policy"
    BUDGET_EXCEEDED = "budget_exceeded"


class BudgetField(StrEnum):
    TOKENS_IN_LIMIT = "tokens_in_limit"
    TOKENS_OUT_LIMIT = "tokens_out_limit"
    COST_LIMIT_USD = "cost_limit_usd"
    TOKENS_IN_USED = "tokens_in_used"
    TOKENS_OUT_USED = "tokens_out_used"
    COST_USED_USD = "cost_used_usd"
    OVERRUNS = "overruns"


BUDGET_LIMIT_FIELDS: frozenset[BudgetField] = frozenset(
    {
        BudgetField.TOKENS_IN_LIMIT,
        BudgetField.TOKENS_OUT_LIMIT,
        BudgetField.COST_LIMIT_USD,
    }
)
BUDGET_USAGE_FIELDS: frozenset[BudgetField] = frozenset(
    {
        BudgetField.TOKENS_IN_USED,
        BudgetField.TOKENS_OUT_USED,
        BudgetField.COST_USED_USD,
    }
)
BUDGET_COUNTER_FIELDS: frozenset[BudgetField] = frozenset(BudgetField)


__all__ = [
    "APPROVAL_TRANSITIONS",
    "BUDGET_COUNTER_FIELDS",
    "BUDGET_LIMIT_FIELDS",
    "BUDGET_USAGE_FIELDS",
    "POLICY_ORDER",
    "POLICY_ORDER_BY_STAGE",
    "ApprovalDecision",
    "ApprovalStatus",
    "BudgetField",
    "PolicyEffect",
    "PolicyStage",
    "PolicyStageSpec",
    "ReasonCode",
    "ToolCallStatus",
    "can_decide_approval",
    "can_transition_approval",
]
