"""Transparent LLM agent runner (M7-T02).

One bounded agent loop inside an existing worker attempt: system + user prompt -> chat
provider -> optional native tool calls through the existing `ToolGateway` (registry, schema,
policy, audit, rate limits) -> tool messages appended -> repeat until a final text answer or
`max_steps`. Observable steps are persisted as `agent.*` / `tool.*` trace events; hidden
reasoning is never requested, stored or displayed.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from ..config import Settings
from ..domain.models import (
    EV_AGENT_ANSWER,
    EV_AGENT_MODEL_CALL,
    EV_AGENT_MODEL_RESPONSE,
    EV_TOOL_REQUESTED,
    EV_TOOL_RESULT,
)
from ..model.chat import (
    ChatMessage,
    ChatProviderError,
    ChatResponse,
    ToolCallSpec,
    default_chat_provider,
)
from ..observability.logs import redact_text
from .runner import (
    EchoRunner,
    RunContext,
    RunnerBlocked,
    RunnerPermanentError,
)

logger = logging.getLogger("agent_platform.worker.llm")

PROMPT_MIN = 1
PROMPT_MAX = 8000
MAX_STEPS_MIN = 1
MAX_STEPS_MAX = 8
DEFAULT_MAX_STEPS = 5
PREVIEW_CHARS = 400
TOOL_CONTENT_CHARS = 6000

SYSTEM_PROMPT = (
    "You are a careful banking support agent. Use the provided tools when they help you "
    "answer; never invent tool results. Policy and audit checks run on every tool call. "
    "When you have enough information, answer concisely and mention which tools you used."
)


def _preview(value: Any, limit: int = PREVIEW_CHARS) -> str:
    if isinstance(value, str):
        text = value
    else:
        try:
            text = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        except (TypeError, ValueError):
            text = str(value)
    text = redact_text(text)
    if len(text) > limit:
        return text[:limit] + "..."
    return text


def _version_key(version: str) -> tuple[tuple[int, Any], ...]:
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part) for part in version.split(".")
    )


class LlmAgentRunner:
    """Runs a single-turn prompt through a chat provider and the platform ToolGateway."""

    def __init__(
        self,
        settings: Settings,
        *,
        gateway: Any,
        chat_provider: Any | None = None,
    ) -> None:
        self.settings = settings
        self.gateway = gateway
        self.repo = gateway.repo
        self._chat = chat_provider

    # -- helpers -----------------------------------------------------------

    def _provider(self) -> Any:
        if self._chat is None:
            self._chat = default_chat_provider(self.settings)
        if self._chat is None:
            raise RunnerPermanentError(
                "model provider is not configured", code="model_provider_not_configured"
            )
        return self._chat

    def _advertised_tools(self) -> list[dict[str, Any]]:
        """OpenAI function specs for registered tool definitions (one per tool name)."""
        latest: dict[str, Any] = {}
        for tool in self.repo.list_tool_definitions():
            current = latest.get(tool.name)
            if current is None or _version_key(tool.version) > _version_key(current.version):
                latest[tool.name] = tool
        specs: list[dict[str, Any]] = []
        for name in sorted(latest):
            tool = latest[name]
            specs.append(
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": f"Registered platform tool {tool.name} (v{tool.version})",
                        "parameters": tool.input_schema or {"type": "object"},
                    },
                }
            )
        return specs

    def _emit(self, ctx: RunContext, event_type: str, **kwargs: Any) -> None:
        if ctx.emit_event is not None:
            ctx.emit_event(event_type, **kwargs)

    def _run_tool(
        self,
        ctx: RunContext,
        call: ToolCallSpec,
        *,
        step: int,
        tool_step: int,
    ) -> ChatMessage:
        self._emit(
            ctx,
            EV_TOOL_REQUESTED,
            message=f"Tool requested: {call.name}",
            details={
                "step": step,
                "tool_step": tool_step,
                "tool_name": call.name,
                "tool_call_id": call.id,
                "arguments_preview": _preview(call.arguments),
            },
        )
        result = self.gateway.handle_tool_call(
            run_id=ctx.run.id,
            attempt_token=str(ctx.run.attempt_token),
            tool_name=call.name,
            tool_version=None,
            arguments=call.arguments,
            step=tool_step,
        )
        body = result.body
        outcome = str(body.get("outcome") or "unknown")
        if result.status_code == 202 or outcome == "awaiting_approval":
            self._emit(
                ctx,
                EV_TOOL_RESULT,
                message=f"Tool requires approval: {call.name}",
                code="approval_required",
                details={
                    "step": step,
                    "tool_step": tool_step,
                    "tool_name": call.name,
                    "tool_call_id": call.id,
                    "outcome": "awaiting_approval",
                },
            )
            raise RunnerBlocked(f"tool call at step {tool_step} requires approval")

        tool_call_id = body.get("tool_call_id")
        record = None
        getter = getattr(self.repo, "get_tool_call", None)
        if getter is not None and isinstance(tool_call_id, str):
            record = getter(tool_call_id)
        policy_rule_id = getattr(record, "policy_rule_id", None)
        reason_code = body.get("reason_code") or getattr(record, "error_code", None)
        output = body.get("output")
        self._emit(
            ctx,
            EV_TOOL_RESULT,
            message=f"Tool {outcome}: {call.name}",
            code=str(reason_code) if reason_code else None,
            details={
                "step": step,
                "tool_step": tool_step,
                "tool_name": call.name,
                "tool_call_id": call.id,
                "tool_call_record_id": tool_call_id,
                "outcome": outcome,
                "reason_code": reason_code,
                "policy_rule_id": policy_rule_id,
                "policy_effect": getattr(record, "policy_effect", None),
                "latency_ms": body.get("latency_ms"),
                "audit_id": body.get("audit_id"),
                "preview": _preview(output if output is not None else body),
            },
        )
        if outcome == "succeeded":
            content: Any = output if output is not None else body
        else:
            content = {
                "error": outcome,
                "reason_code": reason_code,
            }
        try:
            serialized = json.dumps(content, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            serialized = json.dumps({"error": outcome})
        if len(serialized) > TOOL_CONTENT_CHARS:
            serialized = serialized[:TOOL_CONTENT_CHARS] + "...(truncated)"
        return ChatMessage(role="tool", content=serialized, tool_call_id=call.id, name=call.name)

    # -- runner contract ---------------------------------------------------

    def run(self, ctx: RunContext) -> dict[str, Any]:
        data = ctx.run.input or {}
        prompt = data.get("prompt")
        if not isinstance(prompt, str) or not (PROMPT_MIN <= len(prompt.strip()) <= PROMPT_MAX):
            raise RunnerPermanentError(
                f"input.prompt must be a non-blank string of 1..{PROMPT_MAX} characters"
            )
        raw_max_steps = data.get("max_steps", DEFAULT_MAX_STEPS)
        if (
            isinstance(raw_max_steps, bool)
            or not isinstance(raw_max_steps, int)
            or not (MAX_STEPS_MIN <= raw_max_steps <= MAX_STEPS_MAX)
        ):
            raise RunnerPermanentError(
                f"input.max_steps must be an integer of {MAX_STEPS_MIN}..{MAX_STEPS_MAX}"
            )
        max_steps = raw_max_steps
        attempt_token = ctx.run.attempt_token
        if attempt_token is None:
            raise RunnerPermanentError("run has no attempt token")
        if int(ctx.start_step or 1) > 1:
            raise RunnerPermanentError(
                "llm runner does not support approval resume", code="resume_unsupported"
            )

        provider = self._provider()
        model = self.settings.agent_model
        max_tokens = self.settings.agent_max_output_tokens
        tools = self._advertised_tools()
        messages: list[ChatMessage] = [
            ChatMessage(role="system", content=SYSTEM_PROMPT),
            ChatMessage(role="user", content=prompt.strip()),
        ]
        total_prompt = 0
        total_completion = 0
        tool_calls_executed = 0
        tool_step = 0
        model_steps = 0

        for step in range(1, max_steps + 1):
            ctx.check_continue()
            model_steps = step
            self._emit(
                ctx,
                EV_AGENT_MODEL_CALL,
                message=f"Model call step {step} ({model})",
                details={
                    "step": step,
                    "model": model,
                    "message_count": len(messages),
                    "tool_count": len(tools),
                },
            )
            try:
                response: ChatResponse = provider.chat(
                    model=model,
                    messages=messages,
                    tools=tools,
                    max_tokens=max_tokens,
                )
            except ChatProviderError:
                raise RunnerPermanentError(
                    "model provider call failed", code="model_provider_error"
                ) from None
            except Exception:
                logger.warning("model_provider_error step=%s", step, exc_info=False)
                raise RunnerPermanentError(
                    "model provider call failed", code="model_provider_error"
                ) from None

            prompt_tokens = response.prompt_tokens or 0
            completion_tokens = response.completion_tokens or 0
            total_prompt += prompt_tokens
            total_completion += completion_tokens
            self._emit(
                ctx,
                EV_AGENT_MODEL_RESPONSE,
                message=f"Model response step {step}",
                details={
                    "step": step,
                    "model": response.model or model,
                    "has_text": bool(response.text),
                    "tool_call_count": len(response.tool_calls),
                    "tool_names": [call.name for call in response.tool_calls],
                    "prompt_tokens": response.prompt_tokens,
                    "completion_tokens": response.completion_tokens,
                    "text_preview": _preview(response.text or ""),
                },
            )

            if not response.tool_calls:
                answer = (response.text or "").strip()
                if not answer:
                    raise RunnerPermanentError(
                        "model returned neither text nor tool calls",
                        code="model_empty_response",
                    )
                ctx.check_continue()
                self._emit(
                    ctx,
                    EV_AGENT_ANSWER,
                    message="Agent produced final answer",
                    details={
                        "step": step,
                        "answer_preview": _preview(answer),
                        "tool_calls": tool_calls_executed,
                        "prompt_tokens": total_prompt,
                        "completion_tokens": total_completion,
                    },
                )
                return {
                    "answer": answer,
                    "model": model,
                    "steps": model_steps,
                    "tool_calls": tool_calls_executed,
                    "usage": {
                        "prompt_tokens": total_prompt,
                        "completion_tokens": total_completion,
                    },
                }

            if step >= max_steps:
                raise RunnerPermanentError(
                    f"agent reached max_steps ({max_steps}) without a final answer",
                    code="agent_max_steps",
                )

            assistant_calls = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {"name": call.name, "arguments": call.raw_arguments},
                }
                for call in response.tool_calls
            ]
            messages.append(
                ChatMessage(
                    role="assistant", content=response.text, tool_calls=assistant_calls
                )
            )
            for call in response.tool_calls:
                ctx.check_continue()
                tool_step += 1
                tool_calls_executed += 1
                messages.append(
                    self._run_tool(ctx, call, step=step, tool_step=tool_step)
                )

        raise RunnerPermanentError(
            f"agent reached max_steps ({max_steps}) without a final answer",
            code="agent_max_steps",
        )


class AutoRunner:
    """`RUNNER=auto`: prompt inputs go to the LLM runner, everything else to echo."""

    def __init__(self, *, llm: LlmAgentRunner, echo: EchoRunner | None = None) -> None:
        self.llm = llm
        self.echo = echo or EchoRunner()

    def run(self, ctx: RunContext) -> dict[str, Any]:
        data = ctx.run.input or {}
        if isinstance(data, dict) and "prompt" in data:
            return self.llm.run(ctx)
        return self.echo.run(ctx)


__all__ = ["AutoRunner", "LlmAgentRunner", "SYSTEM_PROMPT"]
