"""Approval contract and lifecycle service (M4-T08/T09).

Rows are created pending when a policy decision is `require_approval`; the service records
one-time approve/deny decisions with expiry and attempt-token staleness checks, and exposes a
one-time `consume` guard used before an approved call may run.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..domain.clock import Clock, SystemClock
from ..domain.errors import (
    ApprovalConflict,
    ApprovalExpired,
    ApprovalNotApproved,
    ApprovalNotFound,
    ApprovalReplayed,
    ApprovalStale,
    InvalidApprovalDecision,
    InvalidRequest,
)
from ..mcp.contracts import AuditEvent

ACTOR_MAX = 128
REASON_MAX = 500


@dataclass(frozen=True)
class Approval:
    id: str
    tool_call_id: str
    run_id: str
    attempt_token: str
    reason: str
    decision: str | None
    decided_by: str | None
    decision_reason: str | None
    decided_at: datetime | None
    expires_at: datetime
    status: str
    used_at: datetime | None = None
    used_by_tool_call_id: str | None = None


class ApprovalService:
    def __init__(self, repository: Any, clock: Clock | None = None, queue: Any = None) -> None:
        self.repo = repository
        self.clock = clock or SystemClock()
        self.queue = queue

    def _enqueue_resume(self, approval: Approval) -> None:
        if (
            self.queue is not None
            and approval.status == "approved"
            and approval.decision == "approve"
        ):
            self.queue.enqueue_resume(approval.run_id, approval.id)

    # -- reads -----------------------------------------------------------

    def get_tool_call(self, tool_call_id: str) -> Any:
        return self.repo.get_tool_call(tool_call_id)

    def list_approvals(self, *, status: str | None = None) -> list[Approval]:
        self._sweep_pending()
        return self.repo.list_approvals(status=status)

    def _sweep_pending(self) -> None:
        """Lazily mark overdue or attempt-changed pending approvals so listings are honest."""
        now = self.clock.now()
        for approval in self.repo.list_approvals(status="pending"):
            run = self.repo.get_run(approval.run_id)
            if run is None or run.attempt_token != approval.attempt_token:
                self.repo.transition_approval(
                    approval.id,
                    expected_status="pending",
                    changes={"status": "stale"},
                )
            elif approval.expires_at <= now:
                self.repo.transition_approval(
                    approval.id,
                    expected_status="pending",
                    changes={"status": "expired"},
                )

    # -- decide ----------------------------------------------------------

    @staticmethod
    def _validate_decide_inputs(
        decision: Any, actor: Any, reason: Any
    ) -> tuple[str, str]:
        if decision not in {"approve", "deny"}:
            raise InvalidApprovalDecision("decision must be 'approve' or 'deny'")
        if not isinstance(actor, str) or not actor.strip() or len(actor) > ACTOR_MAX:
            raise InvalidRequest(
                f"actor must be a non-empty string of at most {ACTOR_MAX} characters"
            )
        if not isinstance(reason, str) or not reason.strip() or len(reason) > REASON_MAX:
            raise InvalidRequest(
                f"reason must be a non-empty string of at most {REASON_MAX} characters"
            )
        return actor.strip(), reason.strip()

    def decide(
        self,
        approval_id: str,
        *,
        decision: str,
        actor: str,
        reason: str,
    ) -> Approval:
        actor, reason = self._validate_decide_inputs(decision, actor, reason)
        now = self.clock.now()
        approval = self.repo.get_approval(approval_id)
        if approval is None:
            raise ApprovalNotFound(f"approval {approval_id} not found")
        if approval.status == "expired":
            raise ApprovalExpired("approval has expired")
        if approval.status == "stale":
            raise ApprovalStale("approval is stale for an older attempt")
        if approval.status in {"pending", "approved"} and approval.expires_at <= now:
            self.repo.transition_approval(
                approval.id,
                expected_status=approval.status,
                changes={"status": "expired"},
            )
            raise ApprovalExpired("approval has expired")
        if approval.status in {"approved", "denied"}:
            if approval.decision == decision:
                self._enqueue_resume(approval)
                return approval
            raise ApprovalConflict(
                f"approval already decided as {approval.decision!r}"
            )
        if approval.status != "pending":
            raise ApprovalConflict(f"approval status {approval.status!r} cannot be decided")

        run = self.repo.get_run(approval.run_id)
        if run is None or run.attempt_token != approval.attempt_token:
            self.repo.transition_approval(
                approval.id,
                expected_status="pending",
                changes={"status": "stale"},
            )
            raise ApprovalStale("approval is bound to an older run attempt")

        new_status = "approved" if decision == "approve" else "denied"
        updated = self.repo.transition_approval(
            approval.id,
            expected_status="pending",
            expected_attempt_token=approval.attempt_token,
            changes={
                "status": new_status,
                "decision": decision,
                "decided_by": actor,
                "decision_reason": reason,
                "decided_at": now,
            },
        )
        if updated is None:
            current = self.repo.get_approval(approval.id)
            if current is None:
                raise ApprovalNotFound(f"approval {approval_id} not found")
            if current.status == "expired":
                raise ApprovalExpired("approval has expired")
            if current.status == "stale":
                raise ApprovalStale("approval is stale for an older attempt")
            if current.status in {"approved", "denied"}:
                if current.decision == decision:
                    self._enqueue_resume(current)
                    return current
                raise ApprovalConflict(
                    f"approval already decided as {current.decision!r}"
                )
            raise ApprovalConflict("approval decision raced; retry")
        self._record_decision_audit(updated, actor=actor, decision=decision)
        self._enqueue_resume(updated)
        return updated

    def _record_decision_audit(
        self, approval: Approval, *, actor: str, decision: str
    ) -> None:
        call = self.repo.get_tool_call(approval.tool_call_id)
        self.repo.create_audit_event(
            AuditEvent(
                id=str(uuid.uuid4()),
                ts=approval.decided_at or self.clock.now(),
                actor=actor,
                run_id=approval.run_id,
                attempt_token=approval.attempt_token,
                action="approval.decide",
                tool_name=call.tool_name if call is not None else None,
                tool_version=call.tool_version if call is not None else None,
                decision=decision,
                reason_code=None,
                approval_id=approval.id,
                latency_ms=None,
                meta={
                    "step": call.step if call is not None else None,
                    "status": approval.status,
                },
            )
        )

    # -- one-time use guard ----------------------------------------------

    def _classify_consumption(
        self,
        approval: Approval,
        *,
        tool_call_id: str,
        attempt_token: str,
        now: datetime,
        mark: bool = True,
    ) -> None:
        if approval.status == "stale":
            raise ApprovalStale("approval is stale for an older attempt")
        if approval.status == "expired":
            raise ApprovalExpired("approval has expired")
        if approval.attempt_token != attempt_token:
            if mark and approval.status in {"pending", "approved"}:
                self.repo.transition_approval(
                    approval.id,
                    expected_status=approval.status,
                    changes={"status": "stale"},
                )
            raise ApprovalStale("approval is bound to a different attempt token")
        run = self.repo.get_run(approval.run_id)
        if run is None or run.attempt_token != approval.attempt_token:
            if mark and approval.status in {"pending", "approved"}:
                self.repo.transition_approval(
                    approval.id,
                    expected_status=approval.status,
                    changes={"status": "stale"},
                )
            raise ApprovalStale("run attempt changed since approval")
        if approval.tool_call_id != tool_call_id:
            raise ApprovalReplayed("approval is bound to a different tool call")
        if approval.expires_at <= now:
            if mark and approval.status in {"pending", "approved"}:
                self.repo.transition_approval(
                    approval.id,
                    expected_status=approval.status,
                    changes={"status": "expired"},
                )
            raise ApprovalExpired("approval has expired")
        if approval.used_at is not None:
            raise ApprovalReplayed("approval has already been used")
        if approval.status != "approved" or approval.decision != "approve":
            raise ApprovalNotApproved("approval is not approved")

    def consume(
        self,
        approval_id: str,
        *,
        tool_call_id: str,
        attempt_token: str,
    ) -> Approval:
        """Atomically mark an approved approval used once, or raise the denial reason."""
        now = self.clock.now()
        approval = self.repo.get_approval(approval_id)
        if approval is None:
            raise ApprovalNotFound(f"approval {approval_id} not found")
        self._classify_consumption(
            approval,
            tool_call_id=tool_call_id,
            attempt_token=attempt_token,
            now=now,
            mark=True,
        )
        used = self.repo.mark_approval_used(
            approval.id,
            attempt_token=attempt_token,
            tool_call_id=tool_call_id,
            now=now,
        )
        if used is not None:
            return used
        current = self.repo.get_approval(approval.id)
        if current is None:
            raise ApprovalNotFound(f"approval {approval_id} not found")
        self._classify_consumption(
            current,
            tool_call_id=tool_call_id,
            attempt_token=attempt_token,
            now=now,
            mark=True,
        )
        raise ApprovalReplayed("approval has already been used")


__all__ = ["Approval", "ApprovalService"]
