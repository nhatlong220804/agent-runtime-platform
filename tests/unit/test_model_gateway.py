from __future__ import annotations

import json
import uuid
from decimal import Decimal

import httpx
import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import InvalidRequest
from agent_platform.model.budgets import BudgetService
from agent_platform.model.gateway import (
    FakeModelProvider,
    ModelGateway,
    ModelRequest,
    ModelResponse,
    OpenAICompatibleProvider,
    estimate_input_tokens,
)
from agent_platform.model.pricing import ModelPrice, PricingTable
from agent_platform.service.runs import RunService


def _settings(**overrides):
    payload = {
        "model_tokens_in_limit": 100,
        "model_tokens_out_limit": 50,
        "model_cost_limit_usd": Decimal("1.0"),
    }
    payload.update(overrides)
    return Settings(**payload)


def _pricing():
    return PricingTable(
        version="v1",
        prices={
            ("fake", "echo"): ModelPrice(
                input_per_1k_usd=Decimal("1.0"),
                output_per_1k_usd=Decimal("2.0"),
            )
        },
    )


def _env(*, settings=None, provider=None, pricing=None):
    clock = FakeClock()
    repo = InMemoryRepository()
    settings = settings or _settings()
    pricing = pricing or _pricing()
    provider = provider or FakeModelProvider()
    run = RunService(repo, clock, settings).create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "model gateway test"},
        idempotency_key=f"mg-{uuid.uuid4().hex[:10]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run
    gateway = ModelGateway(
        repo,
        clock=clock,
        settings=settings,
        pricing=pricing,
        provider=provider,
    )
    return clock, repo, run, gateway, provider, pricing


def test_gateway_succeeds_inside_budget_with_fake_provider_exact_usage():
    clock, repo, run, gateway, provider, _ = _env()
    provider.set_response(
        "fake",
        "echo",
        text="hello policy",
        prompt_tokens=60,
        completion_tokens=20,
    )
    token = str(uuid.uuid4())
    result = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="late fee",
        max_output_tokens=20,
    )
    assert provider.calls == [
        {
            "provider": "fake",
            "model": "echo",
            "prompt": "late fee",
            "max_output_tokens": 20,
        }
    ]
    assert result.outcome == "succeeded"
    assert result.text == "hello policy"
    assert result.provider == "fake" and result.model == "echo"
    assert result.called is True and result.overrun is False
    assert result.reason_code is None and result.detail is None
    assert result.prompt_tokens == 60 and result.completion_tokens == 20
    assert result.cost_usd == Decimal("0.1")
    assert result.tokens_unknown is False
    assert result.pricing_version == "v1"

    call = repo.get_model_call(result.model_call_id)
    assert call is not None
    assert call.attempt_token == token
    assert call.outcome == "succeeded"
    assert call.prompt_tokens == 60 and call.completion_tokens == 20
    assert call.cost_usd == Decimal("0.1")
    assert call.tokens_unknown is False
    assert call.pricing_version == "v1"
    assert call.created_at == clock.now()
    budget = repo.get_run_budget(run.id)
    assert budget is not None
    assert budget.tokens_in_used == 60
    assert budget.tokens_out_used == 20
    assert budget.cost_used_usd == Decimal("0.1")
    assert budget.overruns == 0


def test_gateway_refuses_before_call_on_input_output_and_cost_estimates():
    # Output request exceeds the remaining output limit.
    clock, repo, run, gateway, provider, _ = _env()
    token = str(uuid.uuid4())
    denied = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="hi",
        max_output_tokens=51,
    )
    assert denied.outcome == "budget_exceeded"
    assert denied.called is False and denied.overrun is False
    assert denied.text is None
    assert denied.reason_code == "budget_exceeded"
    assert denied.detail == "tokens_out_limit"
    assert denied.tokens_unknown is False
    assert denied.cost_usd is None
    assert provider.calls == []
    call = repo.get_model_call(denied.model_call_id)
    assert call is not None
    assert call.outcome == "budget_exceeded"
    assert call.tokens_unknown is False
    assert call.prompt_tokens is None and call.completion_tokens is None
    assert call.cost_usd is None
    assert call.pricing_version == "v1"
    budget = repo.get_run_budget(run.id)
    assert budget is not None
    assert budget.tokens_in_used == 0 and budget.overruns == 0

    # Estimated input tokens exceed the input limit.
    clock2, repo2, run2, gateway2, provider2, _ = _env(
        settings=_settings(model_tokens_in_limit=5)
    )
    input_denied = gateway2.generate(
        run_id=run2.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt="x" * 24,
    )
    assert input_denied.outcome == "budget_exceeded"
    assert input_denied.called is False
    assert input_denied.detail == "tokens_in_limit"
    assert provider2.calls == []

    # Estimated cost from pricing exceeds the cost limit.
    clock3, repo3, run3, gateway3, provider3, _ = _env(
        settings=_settings(model_cost_limit_usd=Decimal("0.01"))
    )
    cost_denied = gateway3.generate(
        run_id=run3.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt="x" * 400,
    )
    assert cost_denied.outcome == "budget_exceeded"
    assert cost_denied.called is False
    assert cost_denied.detail == "cost_limit_usd"
    assert provider3.calls == []


def test_gateway_post_call_overrun_records_full_usage_and_withholds_text():
    clock, repo, run, gateway, provider, _ = _env()
    provider.set_response(
        "fake",
        "echo",
        text="too much output",
        prompt_tokens=80,
        completion_tokens=60,
    )
    token = str(uuid.uuid4())
    result = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="hi",
        max_output_tokens=20,
    )
    assert result.outcome == "budget_exceeded"
    assert result.called is True and result.overrun is True
    assert result.text is None
    assert result.reason_code == "budget_exceeded"
    assert result.detail == "tokens_out_limit"
    assert result.prompt_tokens == 80 and result.completion_tokens == 60
    assert result.cost_usd == Decimal("0.2")
    assert result.tokens_unknown is False
    assert len(provider.calls) == 1

    call = repo.get_model_call(result.model_call_id)
    assert call is not None
    assert call.outcome == "budget_exceeded"
    assert call.prompt_tokens == 80 and call.completion_tokens == 60
    assert call.cost_usd == Decimal("0.2")
    assert call.tokens_unknown is False
    budget = repo.get_run_budget(run.id)
    assert budget is not None
    assert budget.tokens_in_used == 80
    assert budget.tokens_out_used == 60
    assert budget.cost_used_usd == Decimal("0.2")
    assert budget.overruns == 1

    # A cost-only post-call overrun is also reported as budget_exceeded.
    clock2, repo2, run2, gateway2, provider2, _ = _env(
        settings=_settings(
            model_tokens_in_limit=1000,
            model_tokens_out_limit=1000,
            model_cost_limit_usd=Decimal("0.05"),
        )
    )
    provider2.set_response(
        "fake",
        "echo",
        text="pricey",
        prompt_tokens=60,
        completion_tokens=20,
    )
    cost_result = gateway2.generate(
        run_id=run2.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt="hi",
        max_output_tokens=20,
    )
    assert cost_result.outcome == "budget_exceeded"
    assert cost_result.overrun is True
    assert cost_result.detail == "cost_limit_usd"
    assert cost_result.text is None
    assert cost_result.cost_usd == Decimal("0.1")
    budget2 = repo2.get_run_budget(run2.id)
    assert budget2 is not None and budget2.overruns == 1


def test_gateway_unknown_usage_returns_text_with_null_cost_and_no_budget_delta():
    clock, repo, run, gateway, provider, _ = _env()
    provider.set_response(
        "fake", "echo", text="unmetered answer", prompt_tokens=None, completion_tokens=None
    )
    token = str(uuid.uuid4())
    result = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="hi",
        max_output_tokens=20,
    )
    assert result.outcome == "tokens_unknown"
    assert result.text == "unmetered answer"
    assert result.called is True and result.overrun is False
    assert result.reason_code is None and result.detail is None
    assert result.prompt_tokens is None and result.completion_tokens is None
    assert result.cost_usd is None and result.cost_usd is not Decimal("0")
    assert result.tokens_unknown is True
    call = repo.get_model_call(result.model_call_id)
    assert call is not None
    assert call.outcome == "tokens_unknown"
    assert call.tokens_unknown is True
    assert call.prompt_tokens is None and call.completion_tokens is None
    assert call.cost_usd is None
    assert call.pricing_version == "v1"
    budget = repo.get_run_budget(run.id)
    assert budget is not None
    assert budget.tokens_in_used == 0
    assert budget.tokens_out_used == 0
    assert budget.cost_used_usd == Decimal("0")
    assert budget.overruns == 0

    # Partial usage (one side missing) is still unknown and never zero-cost.
    provider.set_response(
        "fake", "echo", text="partial", prompt_tokens=7, completion_tokens=None
    )
    partial = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="hi",
    )
    assert partial.outcome == "tokens_unknown"
    assert partial.prompt_tokens == 7 and partial.completion_tokens is None
    assert partial.cost_usd is None and partial.tokens_unknown is True
    partial_call = repo.get_model_call(partial.model_call_id)
    assert partial_call is not None
    assert partial_call.prompt_tokens == 7 and partial_call.cost_usd is None
    budget = repo.get_run_budget(run.id)
    assert budget is not None and budget.tokens_in_used == 0 and budget.overruns == 0


def test_gateway_provider_error_records_unknown_and_never_leaks_message():
    clock, repo, run, gateway, provider, _ = _env()
    provider.set_error("fake", "echo", RuntimeError("boom secret=sk-test"))
    result = gateway.generate(
        run_id=run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt="hi",
        max_output_tokens=10,
    )
    assert result.outcome == "provider_error"
    assert result.called is True and result.overrun is False
    assert result.text is None
    assert result.reason_code == "provider_error"
    assert result.detail == "provider_call_failed"
    assert result.tokens_unknown is True
    assert result.cost_usd is None
    assert "sk-test" not in json.dumps(
        {
            "outcome": result.outcome,
            "detail": result.detail,
            "reason_code": result.reason_code,
        }
    )
    call = repo.get_model_call(result.model_call_id)
    assert call is not None
    assert call.outcome == "provider_error"
    assert call.tokens_unknown is True
    assert call.cost_usd is None
    budget = repo.get_run_budget(run.id)
    assert budget is not None
    assert budget.tokens_in_used == 0 and budget.overruns == 0
    assert len(provider.calls) == 1


def test_gateway_validates_inputs_and_estimates_input_tokens():
    assert estimate_input_tokens("abcd") == 1
    assert estimate_input_tokens("abcde") == 2
    assert estimate_input_tokens("é" * 4) == 2

    clock, repo, run, gateway, provider, _ = _env()
    token = str(uuid.uuid4())
    for kwargs in (
        {"prompt": ""},
        {"prompt": "   "},
        {"prompt": 5},
        {"provider": " ", "prompt": "hi"},
        {"model": "", "prompt": "hi"},
        {"attempt_token": "not-a-uuid", "prompt": "hi"},
        {"prompt": "hi", "max_output_tokens": 0},
        {"prompt": "hi", "max_output_tokens": -1},
        {"prompt": "hi", "max_output_tokens": True},
    ):
        payload = {
            "run_id": run.id,
            "attempt_token": token,
            "provider": "fake",
            "model": "echo",
            "prompt": "hi",
            "max_output_tokens": 10,
        }
        payload.update(kwargs)
        with pytest.raises(InvalidRequest):
            gateway.generate(**payload)
    assert provider.calls == []
    assert repo.list_model_calls(run_id=run.id) == []
    with pytest.raises(InvalidRequest):
        BudgetService(repo, clock, _settings()).record_usage(
            run.id,
            attempt_token="not-a-uuid",
            provider="fake",
            model="echo",
            prompt_tokens=1,
            completion_tokens=1,
        )


def test_http_provider_maps_requests_usage_unknown_and_errors():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        payload = json.loads(request.content)
        if payload["messages"][0]["content"] == "missing usage":
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": "http no usage"}}]},
            )
        if payload["messages"][0]["content"] == "fail":
            return httpx.Response(503, json={"error": "overloaded secret=sk-x"})
        if payload["messages"][0]["content"] == "malformed":
            return httpx.Response(
                200,
                content=b"not-json",
                headers={"content-type": "application/json"},
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "http answer"}}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 10},
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = OpenAICompatibleProvider(
        base_url="http://model.local/v1/",
        api_key="test-key",
        timeout_seconds=5.0,
        client=client,
    )
    clock, repo, run, gateway, _, _ = _env(provider=provider)
    token = str(uuid.uuid4())
    result = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="hello http",
        max_output_tokens=12,
    )
    assert result.outcome == "succeeded"
    assert result.text == "http answer"
    assert result.prompt_tokens == 30 and result.completion_tokens == 10
    assert result.cost_usd == Decimal("0.05")
    request = seen[0]
    assert str(request.url) == "http://model.local/v1/chat/completions"
    assert request.method == "POST"
    assert request.headers["authorization"] == "Bearer test-key"
    body = json.loads(request.content)
    assert body == {
        "model": "echo",
        "messages": [{"role": "user", "content": "hello http"}],
        "max_tokens": 12,
    }

    missing = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="missing usage",
        max_output_tokens=5,
    )
    assert missing.outcome == "tokens_unknown"
    assert missing.text == "http no usage"
    assert missing.cost_usd is None and missing.tokens_unknown is True
    body2 = json.loads(seen[1].content)
    assert body2["max_tokens"] == 5

    failed = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="fail",
    )
    assert failed.outcome == "provider_error"
    assert failed.text is None and failed.tokens_unknown is True
    assert failed.cost_usd is None
    assert "sk-x" not in json.dumps({"detail": failed.detail})

    malformed = gateway.generate(
        run_id=run.id,
        attempt_token=token,
        provider="fake",
        model="echo",
        prompt="malformed",
    )
    assert malformed.outcome == "provider_error"
    assert malformed.tokens_unknown is True
    client.close()


def test_default_provider_is_fake_and_provider_protocol_shapes():
    provider = FakeModelProvider()
    response = provider.complete(
        ModelRequest(
            provider="fake",
            model="echo",
            prompt="hello there",
            max_output_tokens=8,
        )
    )
    assert isinstance(response, ModelResponse)
    assert response.prompt_tokens == estimate_input_tokens("hello there")
    assert response.completion_tokens is not None and response.completion_tokens >= 1
    assert "fake" in response.text
