"""Runner contract and the M1 inert EchoRunner.

EchoRunner executes no untrusted code and has no external side effects. Its only job is to
exercise the control plane: bounded wait, cooperative cancellation check, deadline check and
an optional number of simulated transient failures. Real sandboxed execution arrives in M2.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ..domain.clock import Clock
from ..domain.models import Run


class RunnerError(Exception):
    """Base class for runner outcomes that map to run failure states."""

    default_code: str | None = None

    def __init__(self, message: str = "", *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code or self.default_code


class RunnerTransientError(RunnerError):
    """Retryable failure; the worker may requeue if attempts remain."""

    default_code = "runner_transient"


class RunnerPermanentError(RunnerError):
    """Non-retryable failure; the run fails immediately."""

    default_code = "runner_permanent"


class RunnerTimeout(RunnerError):
    """The execution deadline was exceeded."""


class RunnerCancelled(RunnerError):
    """Cooperative cancellation was requested while running."""


class RunnerBlocked(RunnerError):
    """Execution paused on an approval gate; a resume job will re-enter the saved step."""

    default_code = "approval_required"


@dataclass(frozen=True)
class RunContext:
    run: Run
    clock: Clock
    check_continue: Callable[[], None]
    start_step: int = 1
    emit_event: Callable[..., None] | None = None


class Runner(Protocol):
    def run(self, ctx: RunContext) -> dict[str, Any]: ...


class EchoRunner:
    """Deterministic inert runner used only to validate the M1 control plane."""

    max_work_seconds = 30.0
    max_fail_times = 10

    def run(self, ctx: RunContext) -> dict[str, Any]:
        data = ctx.run.input or {}
        message = data.get("message")
        if not isinstance(message, str) or not (1 <= len(message) <= 2000):
            raise RunnerPermanentError("input.message must be a string of 1..2000 characters")

        try:
            work_seconds = float(data.get("work_seconds", 0.0) or 0.0)
            fail_times = int(data.get("fail_times", 0) or 0)
        except (TypeError, ValueError) as exc:
            raise RunnerPermanentError("work_seconds/fail_times must be numeric") from exc

        if not (0.0 <= work_seconds <= self.max_work_seconds):
            raise RunnerPermanentError("work_seconds must be between 0 and 30")
        if not (0 <= fail_times <= self.max_fail_times):
            raise RunnerPermanentError("fail_times must be between 0 and 10")

        # Simulated transient failures for the first `fail_times` attempts.
        if ctx.run.attempt <= fail_times:
            raise RunnerTransientError(f"simulated transient failure on attempt {ctx.run.attempt}")

        remaining = work_seconds
        while remaining > 1e-9:
            ctx.check_continue()
            step = min(0.05, remaining)
            ctx.clock.sleep(step)
            remaining -= step
        ctx.check_continue()
        return {"message": message, "echo": True, "work_seconds": work_seconds}
