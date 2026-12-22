"""Run status enum and the explicit transition table.

`blocked` is the approval gate (M4-T08): running -> blocked when a tool call needs approval.
The resume job re-enters the same attempt directly with blocked -> running (M4-T10), keeping
the attempt_token and persisted step cursor; blocked -> cancelled reserves operator cancel.
No other transition enters or leaves blocked.
"""

from __future__ import annotations

from enum import StrEnum

from .errors import InvalidTransition


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    BLOCKED = "blocked"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    CANCELLED = "cancelled"


TERMINAL_STATUSES: frozenset[RunStatus] = frozenset(
    {RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.TIMED_OUT, RunStatus.CANCELLED}
)

# Legal transitions in M1. Running -> Queued is the retry path (transient failure with
# attempts left). Terminal states have no outgoing edges.
ALLOWED_TRANSITIONS: dict[RunStatus, frozenset[RunStatus]] = {
    RunStatus.QUEUED: frozenset({RunStatus.RUNNING, RunStatus.CANCELLED}),
    RunStatus.RUNNING: frozenset(
        {
            RunStatus.SUCCEEDED,
            RunStatus.FAILED,
            RunStatus.TIMED_OUT,
            RunStatus.CANCELLED,
            RunStatus.QUEUED,
            RunStatus.BLOCKED,
        }
    ),
    RunStatus.BLOCKED: frozenset({RunStatus.RUNNING, RunStatus.CANCELLED}),
    RunStatus.SUCCEEDED: frozenset(),
    RunStatus.FAILED: frozenset(),
    RunStatus.TIMED_OUT: frozenset(),
    RunStatus.CANCELLED: frozenset(),
}


def is_terminal(status: RunStatus) -> bool:
    return status in TERMINAL_STATUSES


def can_transition(from_status: RunStatus, to_status: RunStatus) -> bool:
    return to_status in ALLOWED_TRANSITIONS.get(from_status, frozenset())


def ensure_transition(
    from_status: RunStatus, to_status: RunStatus, detail: str | None = None
) -> None:
    if not can_transition(from_status, to_status):
        raise InvalidTransition(from_status, to_status, detail)


def is_valid_status_value(value: str) -> bool:
    try:
        RunStatus(value)
    except ValueError:
        return False
    return True
