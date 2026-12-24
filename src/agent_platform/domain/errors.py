"""Domain exceptions with stable machine-readable codes."""

from __future__ import annotations


class DomainError(Exception):
    """Base class. Subclasses carry a stable `code` and an HTTP status for the API layer."""

    code: str = "domain_error"
    http_status: int = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class RunNotFound(DomainError):
    code = "run_not_found"
    http_status = 404


class ScheduleNotFound(DomainError):
    code = "schedule_not_found"
    http_status = 404


class InvalidTransition(DomainError):
    code = "invalid_transition"
    http_status = 409

    def __init__(self, from_status: object, to_status: object, detail: str | None = None) -> None:
        self.from_status = str(from_status)
        self.to_status = str(to_status)
        message = f"illegal transition {self.from_status} -> {self.to_status}"
        if detail:
            message = f"{message}: {detail}"
        super().__init__(message)


class IdempotencyConflict(DomainError):
    code = "idempotency_conflict"
    http_status = 409


class QueueUnavailable(DomainError):
    code = "queue_unavailable"
    http_status = 503


class InvalidRequest(DomainError):
    code = "invalid_request"
    http_status = 422


class WebhookSourceNotFound(DomainError):
    code = "webhook_source_not_found"
    http_status = 404


class WebhookSignatureInvalid(DomainError):
    code = "webhook_signature_invalid"
    http_status = 401


class WebhookTimestampSkew(DomainError):
    code = "webhook_timestamp_skew"
    http_status = 401


class McpServerNotFound(DomainError):
    code = "mcp_server_not_found"
    http_status = 404


class McpServerExists(DomainError):
    code = "mcp_server_exists"
    http_status = 409


class McpServerUnavailable(DomainError):
    code = "server_unavailable"
    http_status = 502


class ToolVersionConflict(DomainError):
    code = "tool_version_conflict"
    http_status = 409


class PolicyRuleNotFound(DomainError):
    code = "policy_rule_not_found"
    http_status = 404


class ApprovalNotFound(DomainError):
    code = "approval_not_found"
    http_status = 404


class InvalidApprovalDecision(DomainError):
    code = "invalid_approval_decision"
    http_status = 422


class ApprovalExpired(DomainError):
    code = "approval_expired"
    http_status = 409


class ApprovalStale(DomainError):
    code = "approval_stale"
    http_status = 409


class ApprovalReplayed(DomainError):
    code = "approval_replayed"
    http_status = 409


class ApprovalConflict(DomainError):
    code = "decision_conflict"
    http_status = 409


class ApprovalNotApproved(DomainError):
    code = "approval_required"
    http_status = 409


class IdempotencyKeyExists(Exception):
    """Internal: raised by a repository when (agent_name, idempotency_key) already exists."""


class McpServerNameExists(Exception):
    """Internal: raised by a repository when mcp_servers.name already exists."""


class ToolDefinitionExists(Exception):
    """Internal: raised by a repository on duplicate (server_id, name, version)."""


class ToolCallExists(Exception):
    """Internal: raised by a repository on duplicate (run_id, attempt_token, step)."""


class ApprovalExists(Exception):
    """Internal: raised by a repository when an approval for a tool call already exists."""


class BudgetExists(Exception):
    """Internal: raised by a repository when a run budget row already exists."""


class TriggerKeyExists(Exception):
    """Internal: raised by a repository when a non-null trigger_key already exists."""


class AgentVersionConflict(Exception):
    """Internal: raised by a repository on duplicate (agent_id, version)."""


class RepositoryUnavailable(Exception):
    """Internal: raised when the database cannot be reached."""
