from __future__ import annotations

import json

import httpx
import pytest

from agent_platform.model.chat import (
    ChatMessage,
    ChatProviderError,
    OpenAICompatibleChatProvider,
)


def test_chat_provider_posts_messages_tools_and_parses_tool_call_and_usage():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://llm.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer secret-key"
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "search_policy",
                                        "arguments": '{"query": "late fee"}',
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 42, "completion_tokens": 7},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleChatProvider(
        base_url="https://llm.test/v1/",
        api_key="secret-key",
        timeout_seconds=12,
        client=client,
    )
    response = provider.chat(
        model="gpt-6.2-sol",
        messages=[ChatMessage(role="user", content="Find the late fee policy")],
        tools=[
            {
                "type": "function",
                "function": {
                    "name": "search_policy",
                    "description": "Search policy",
                    "parameters": {"type": "object"},
                },
            }
        ],
        max_tokens=256,
    )

    body = seen[0]
    assert body["model"] == "gpt-6.2-sol"
    assert body["messages"] == [{"role": "user", "content": "Find the late fee policy"}]
    assert body["tools"][0]["function"]["name"] == "search_policy"
    assert body["max_tokens"] == 256
    assert response.text is None
    assert len(response.tool_calls) == 1
    call = response.tool_calls[0]
    assert call.id == "call_1"
    assert call.name == "search_policy"
    assert call.arguments == {"query": "late fee"}
    assert call.raw_arguments == '{"query": "late fee"}'
    assert response.prompt_tokens == 42
    assert response.completion_tokens == 7


def test_chat_provider_parses_plain_text_and_missing_usage_as_none():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": "hello"}}],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleChatProvider(
        base_url="https://llm.test/v1", api_key="secret-key", client=client
    )
    response = provider.chat(
        model="m", messages=[ChatMessage(role="user", content="hi")], tools=[]
    )
    assert response.text == "hello"
    assert response.tool_calls == []
    assert response.prompt_tokens is None
    assert response.completion_tokens is None


def test_chat_provider_errors_are_safe_and_never_include_api_key():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="upstream exploded secret-key")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleChatProvider(
        base_url="https://llm.test/v1", api_key="secret-key", client=client
    )
    with pytest.raises(ChatProviderError) as raised:
        provider.chat(
            model="m", messages=[ChatMessage(role="user", content="hi")], tools=[]
        )
    assert "secret-key" not in str(raised.value)
    assert "500" in str(raised.value)


def test_chat_provider_rejects_malformed_tool_arguments():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": None,
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "x", "arguments": "not-json"},
                                }
                            ],
                        }
                    }
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleChatProvider(
        base_url="https://llm.test/v1", client=client
    )
    with pytest.raises(ChatProviderError):
        provider.chat(
            model="m", messages=[ChatMessage(role="user", content="hi")], tools=[]
        )
