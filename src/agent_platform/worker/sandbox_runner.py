"""Adapter from the M1 worker Runner protocol to the M2 SandboxRunner contract.

The adapter builds a SandboxSpec from a claimed Run, calls the sandbox and maps the returned
facts onto the worker's typed runner errors. It never writes run state; the Worker keeps the
single-terminal-writer invariant.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..domain.models import Run
from ..sandbox.contract import Limits, SandboxResult, SandboxRunner, SandboxSpec
from .runner import (
    RunContext,
    RunnerPermanentError,
    RunnerTimeout,
    RunnerTransientError,
)


def _default_limits(run: Run) -> Limits:
    return Limits(wall_seconds=run.timeout_seconds)


class SandboxTaskRunner:
    def __init__(
        self,
        sandbox: SandboxRunner,
        limits_factory: Callable[[Run], Limits] | None = None,
    ) -> None:
        self.sandbox = sandbox
        self.limits_factory = limits_factory or _default_limits

    def run(self, ctx: RunContext) -> dict[str, Any]:
        spec = self._build_spec(ctx.run)
        result = self.sandbox.run(spec)
        return map_sandbox_result(result)

    def _build_spec(self, run: Run) -> SandboxSpec:
        data = run.input or {}
        image = data.get("image")
        command = data.get("command")
        workspace_in = data.get("workspace_in")
        if (
            not isinstance(image, str)
            or not image
            or not isinstance(command, list)
            or not command
            or any(not isinstance(part, str) or not part for part in command)
            or (
                workspace_in is not None
                and (not isinstance(workspace_in, str) or not workspace_in)
            )
        ):
            raise RunnerPermanentError(
                "sandbox input requires image (non-empty str), command (non-empty list[str]) "
                "and optional workspace_in (non-empty str)",
                code="sandbox_invalid_spec",
            )
        try:
            return SandboxSpec(
                run_id=run.id,
                attempt=run.attempt,
                attempt_token=f"{run.id}:{run.attempt}",
                image=image,
                command=list(command),
                workspace_in=workspace_in,
                limits=self.limits_factory(run),
            )
        except ValueError as exc:
            raise RunnerPermanentError(
                f"invalid sandbox spec: {exc}", code="sandbox_invalid_spec"
            ) from exc


def map_sandbox_result(result: SandboxResult) -> dict[str, Any]:
    if result.error:
        if result.error == "daemon_unavailable":
            raise RunnerTransientError(
                "sandbox daemon unavailable", code="sandbox_daemon_unavailable"
            )
        if result.error == "image_missing":
            raise RunnerPermanentError("sandbox image missing", code="sandbox_image_missing")
        raise RunnerPermanentError(f"sandbox error: {result.error}", code="sandbox_failed")

    if result.timed_out:
        raise RunnerTimeout("sandbox execution timed out")
    if result.oom_killed:
        raise RunnerPermanentError(
            f"sandbox container was OOM killed (exit_code={result.exit_code})",
            code="sandbox_oom",
        )
    if result.exit_code is None:
        raise RunnerPermanentError("sandbox returned no exit code", code="sandbox_failed")
    if result.exit_code != 0:
        raise RunnerPermanentError(
            f"sandbox exited with code {result.exit_code}",
            code="sandbox_exit_nonzero",
        )
    return {
        "exit_code": 0,
        "duration_ms": result.duration_ms,
        "stdout_ref": result.stdout_ref,
        "stderr_ref": result.stderr_ref,
        "stdout_truncated": result.stdout_truncated,
        "stderr_truncated": result.stderr_truncated,
        "workspace_out": result.workspace_out,
    }
