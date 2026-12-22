"""Approval contract (M4-T08).

Rows are created pending when a policy decision is `require_approval`; the decision lifecycle
(approve/deny/expiry/stale) is added in M4-T09 and resume in M4-T10.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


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


__all__ = ["Approval"]
