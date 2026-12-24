"""OpenAI-compatible chat provider with native tool calling (M7-T01).

The API key is supplied from environment only (`MODEL_PROVIDER_API_KEY`), is not logged,
and is never included in errors or persisted data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx


class ChatProviderError(Exception):
    """Safe provider error: message never contains the API key or raw upstream body."""


@dataclass(frozen=True)
class ChatMessage:
    role: str
    content: str | None = None
    tool_calls: list[dict[str, Any]] | None = None
    tool_call_id: str | None = None
    name: str | None = None

    def to_openai(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"role": self.role}
        if self.content is not None or not self.tool_calls:
            payload["content"] = self.content if self.content is not None else ""
        if self.tool_calls:
            payload["tool_calls"] = self.tool_calls
        if self.tool_call_id is not None:
            payload["tool_call_id"] = self.tool_call_id
        if self.name is not None:
            payload["name"] = self.name
        return payload


@dataclass(frozen=True)
class ToolCallSpec:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str


@dataclass(frozen=True)
class ChatResponse:
    text: str | None
    tool_calls: list[ToolCallSpec] = field(default_factory=list)
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    model: str = ""


class ChatProvider(Protocol):
    def chat(
        self,
        *,
        model: str,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]],
        max_tokens: int | None = None,
    ) -> ChatResponse: ...


def _parse_usage(data: dict[str, Any]) -> tuple[int | None, int | None]:
    usage = data.get("usage")
    if usage is None:
        return None, None
    if not isinstance(usage, dict):
        raise ChatProviderError("provider usage must be an object")
    values: list[int | None] = []
    for key in ("prompt_tokens", "completion_tokens"):
        value = usage.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int) or value < 0
        ):
            raise ChatProviderError(f"provider {key} must be null or a non-negative integer")
        values.append(value)
    return values[0], values[1]


class OpenAICompatibleChatProvider:
    """Minimal OpenAI-compatible `/chat/completions` client with tool calling."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None = None,
        timeout_seconds: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url must be non-empty")
        self.base_url = base_url.strip().rstrip("/")
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout_seconds)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def chat(
        self,
        *,
        model: str,
        messages: list[ChatMessage],
        tools: list[dict[str, Any]],
        max_tokens: int | None = None,
    ) -> ChatResponse:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict[str, Any] = {
            "model": model,
            "messages": [message.to_openai() for message in messages],
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        try:
            response = self._client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
                timeout=self.timeout_seconds,
            )
        except httpx.HTTPError as exc:
            raise ChatProviderError("provider request failed") from exc
        if not 200 <= response.status_code < 300:
            raise ChatProviderError(f"provider returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise ChatProviderError("provider response is not JSON") from exc
        if not isinstance(data, dict):
            raise ChatProviderError("provider response must be an object")
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ChatProviderError("provider response missing message") from exc
        if not isinstance(message, dict):
            raise ChatProviderError("provider message must be an object")

        raw_content = message.get("content")
        if raw_content is not None and not isinstance(raw_content, str):
            raise ChatProviderError("provider response content must be a string or null")
        raw_tool_calls = message.get("tool_calls")
        if raw_tool_calls is not None and not isinstance(raw_tool_calls, list):
            raise ChatProviderError("provider tool_calls must be a list")
        calls: list[ToolCallSpec] = []
        for item in raw_tool_calls or []:
            if not isinstance(item, dict):
                raise ChatProviderError("provider tool call must be an object")
            call_id = item.get("id")
            function = item.get("function")
            if not isinstance(call_id, str) or not call_id:
                raise ChatProviderError("provider tool call missing id")
            if not isinstance(function, dict):
                raise ChatProviderError("provider tool call missing function")
            name = function.get("name")
            raw_arguments = function.get("arguments")
            if not isinstance(name, str) or not name:
                raise ChatProviderError("provider tool call missing function name")
            if not isinstance(raw_arguments, str):
                raise ChatProviderError("provider tool call arguments must be a JSON string")
            try:
                parsed = json.loads(raw_arguments)
            except ValueError as exc:
                raise ChatProviderError("provider tool call arguments are not valid JSON") from exc
            if not isinstance(parsed, dict):
                raise ChatProviderError("provider tool call arguments must be a JSON object")
            calls.append(
                ToolCallSpec(
                    id=call_id,
                    name=name,
                    arguments=parsed,
                    raw_arguments=raw_arguments,
                )
            )
        if raw_content is None and not calls:
            raise ChatProviderError("provider response has neither text nor tool calls")
        prompt_tokens, completion_tokens = _parse_usage(data)
        return ChatResponse(
            text=raw_content,
            tool_calls=calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            model=model,
        )


def default_chat_provider(settings: Any) -> OpenAICompatibleChatProvider | None:
    url = getattr(settings, "model_provider_url", "")
    if not isinstance(url, str) or not url.strip():
        return None
    return OpenAICompatibleChatProvider(
        base_url=url,
        api_key=getattr(settings, "model_provider_api_key", "") or None,
        timeout_seconds=float(getattr(settings, "model_provider_timeout_seconds", 30.0)),
    )


__all__ = [
    "ChatMessage",
    "ChatProvider",
    "ChatProviderError",
    "ChatResponse",
    "OpenAICompatibleChatProvider",
    "ToolCallSpec",
    "default_chat_provider",
]
