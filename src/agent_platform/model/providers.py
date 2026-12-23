"""Model provider boundary: deterministic fake + HTTP OpenAI-compatible client (M4-T12)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from ..config import Settings

MAX_OUTPUT_TOKENS = 100_000
MAX_PROMPT_BYTES = 256 * 1024


def estimate_input_tokens(text: str) -> int:
    """Deterministic pre-check estimate: 4 UTF-8 bytes per token, minimum 1."""
    return max(1, (len(text.encode("utf-8")) + 3) // 4)


@dataclass(frozen=True)
class ModelRequest:
    provider: str
    model: str
    prompt: str
    max_output_tokens: int | None = None


@dataclass(frozen=True)
class ModelResponse:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None


class ModelProviderError(Exception):
    """Provider call failed or returned a malformed response; message is safe to log."""


class ModelProvider(Protocol):
    def complete(self, request: ModelRequest) -> ModelResponse: ...


class FakeModelProvider:
    """Deterministic provider for tests; explicit exact usage or unknown usage."""

    def __init__(self) -> None:
        self.responses: dict[tuple[str, str], ModelResponse] = {}
        self.errors: dict[tuple[str, str], Exception] = {}
        self.calls: list[dict[str, Any]] = []

    def set_response(
        self,
        provider: str,
        model: str,
        *,
        text: str = "fake response",
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> None:
        self.responses[(provider, model)] = ModelResponse(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

    def set_error(self, provider: str, model: str, error: Exception) -> None:
        self.errors[(provider, model)] = error

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(
            {
                "provider": request.provider,
                "model": request.model,
                "prompt": request.prompt,
                "max_output_tokens": request.max_output_tokens,
            }
        )
        key = (request.provider, request.model)
        error = self.errors.get(key)
        if error is not None:
            raise error
        response = self.responses.get(key)
        if response is not None:
            return response
        text = f"fake answer for {request.provider}/{request.model}"
        return ModelResponse(
            text=text,
            prompt_tokens=estimate_input_tokens(request.prompt),
            completion_tokens=max(1, len(text.split())),
        )


class OpenAICompatibleProvider:
    """Minimal OpenAI-compatible `/chat/completions` HTTP provider.

    Configured by `MODEL_PROVIDER_URL`, optional `MODEL_PROVIDER_API_KEY` (env only, never
    stored/logged) and timeout. A caller-supplied `client` allows deterministic tests with
    `httpx.MockTransport` without real network calls.
    """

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

    def complete(self, request: ModelRequest) -> ModelResponse:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": "user", "content": request.prompt}],
        }
        if request.max_output_tokens is not None:
            payload["max_tokens"] = request.max_output_tokens
        try:
            response = self._client.post(
                f"{self.base_url}/chat/completions", json=payload, headers=headers
            )
        except httpx.HTTPError as exc:
            raise ModelProviderError("provider request failed") from exc
        if not 200 <= response.status_code < 300:
            raise ModelProviderError(f"provider returned HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise ModelProviderError("provider response is not JSON") from exc
        if not isinstance(data, dict):
            raise ModelProviderError("provider response must be an object")
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelProviderError("provider response missing text") from exc
        if not isinstance(text, str):
            raise ModelProviderError("provider response text must be a string")
        usage = data.get("usage") or {}
        if not isinstance(usage, dict):
            raise ModelProviderError("provider usage must be an object")
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        for name, value in (
            ("prompt_tokens", prompt_tokens),
            ("completion_tokens", completion_tokens),
        ):
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, int) or value < 0
            ):
                raise ModelProviderError(
                    f"provider {name} must be null or a non-negative integer"
                )
        return ModelResponse(
            text=text,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )


def default_model_provider(settings: Settings) -> ModelProvider:
    url = getattr(settings, "model_provider_url", "")
    if isinstance(url, str) and url.strip():
        api_key = getattr(settings, "model_provider_api_key", "") or None
        timeout = float(getattr(settings, "model_provider_timeout_seconds", 30.0))
        return OpenAICompatibleProvider(
            base_url=url, api_key=api_key, timeout_seconds=timeout
        )
    return FakeModelProvider()


__all__ = [
    "FakeModelProvider",
    "MAX_OUTPUT_TOKENS",
    "MAX_PROMPT_BYTES",
    "ModelProvider",
    "ModelProviderError",
    "ModelRequest",
    "ModelResponse",
    "OpenAICompatibleProvider",
    "default_model_provider",
    "estimate_input_tokens",
]
