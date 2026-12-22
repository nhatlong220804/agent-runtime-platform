"""Deterministic tool-calling workload for the M4 approval/resume loop.

Input contract (bounded, JSON object):
    {"message": str, "tool_calls": [
        {"tool": {"name": str, "version"?: str}, "arguments": object},
        ...
    ]}

Steps are 1-based positions in the list. The runner starts at `ctx.start_step` so a resumed
attempt re-enters the persisted step cursor instead of replaying earlier steps. A 202
`awaiting_approval` gateway response raises `RunnerBlocked`: the gateway has already moved the
run to `blocked`, so the worker exits cleanly without writing a terminal state. The approval
resume job re-enters the same attempt token at the saved cursor; the gateway then consumes the
approved once and executes the call.
"""

from __future__ import annotations

from typing import Any

from ..policy.enums import ToolCallStatus
from .runner import (
    RunContext,
    RunnerBlocked,
    RunnerPermanentError,
)

MAX_TOOL_CALLS = 10


class ToolCallingRunner:
    def __init__(self, gateway: Any) -> None:
        self.gateway = gateway

    def run(self, ctx: RunContext) -> dict[str, Any]:
        script = (ctx.run.input or {}).get("tool_calls")
        if not isinstance(script, list) or not 1 <= len(script) <= MAX_TOOL_CALLS:
            raise RunnerPermanentError(
                f"input.tool_calls must be a list of 1..{MAX_TOOL_CALLS} calls"
            )
        attempt_token = ctx.run.attempt_token
        if attempt_token is None:
            raise RunnerPermanentError("run has no attempt token")
        start_step = max(1, int(ctx.start_step or 1))
        results: list[dict[str, Any]] = []
        step = start_step
        while step <= len(script):
            ctx.check_continue()
            spec = script[step - 1]
            if not isinstance(spec, dict):
                raise RunnerPermanentError(f"tool_calls[{step - 1}] must be an object")
            tool = spec.get("tool")
            arguments = spec.get("arguments")
            if not isinstance(tool, dict):
                raise RunnerPermanentError(f"tool_calls[{step - 1}].tool must be an object")
            name = tool.get("name")
            version = tool.get("version")
            if not isinstance(name, str) or not name:
                raise RunnerPermanentError(
                    f"tool_calls[{step - 1}].tool.name must be a non-empty string"
                )
            if version is not None and not isinstance(version, str):
                raise RunnerPermanentError(
                    f"tool_calls[{step - 1}].tool.version must be a string"
                )
            if not isinstance(arguments, dict):
                raise RunnerPermanentError(
                    f"tool_calls[{step - 1}].arguments must be an object"
                )
            result = self.gateway.handle_tool_call(
                run_id=ctx.run.id,
                attempt_token=str(attempt_token),
                tool_name=name,
                tool_version=version,
                arguments=arguments,
                step=step,
            )
            body = result.body
            outcome = body.get("outcome")
            if result.status_code == 202 or outcome == "awaiting_approval":
                raise RunnerBlocked(
                    f"tool call at step {step} requires approval"
                )
            if outcome != "succeeded":
                code = str(body.get("reason_code") or outcome or "tool_call_failed")
                raise RunnerPermanentError(
                    f"tool call at step {step} ended {outcome}: {code}",
                    code=code[:64],
                )
            if body.get("tool_call_id") is not None:
                call = None
                getter = getattr(self.gateway.repo, "get_tool_call", None)
                if getter is not None:
                    call = getter(body["tool_call_id"])
                if call is not None and call.status == ToolCallStatus.FAILED.value:
                    raise RunnerPermanentError(
                        f"tool call at step {step} failed",
                        code=str(call.error_code or "tool_call_failed")[:64],
                    )
            results.append(body.get("output") or {})
            step += 1
        return {
            "message": (ctx.run.input or {}).get("message", "tool calls completed"),
            "resumed_from_step": start_step,
            "steps_completed": len(script),
            "tool_results": results,
        }
