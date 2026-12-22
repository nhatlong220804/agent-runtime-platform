from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import BudgetExists, InvalidRequest, RunNotFound
from agent_platform.model.budgets import BudgetService
from agent_platform.model.contracts import ModelCall, RunBudget
from agent_platform.model.pricing import (
    ModelPrice,
    PricingTable,
    pricing_from_json,
)
from agent_platform.service.runs import RunService


def _run(repo: InMemoryRepository, clock: FakeClock):
    service = RunService(repo, clock)
    return service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "budget test"},
        idempotency_key=f"budget-{uuid.uuid4().hex[:10]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run


def _env(
    *,
    tokens_in_limit: int = 100,
    tokens_out_limit: int = 50,
    cost_limit_usd: str = "1.0",
    pricing: PricingTable | None = None,
):
    clock = FakeClock()
    repo = InMemoryRepository()
    settings = Settings(
        model_tokens_in_limit=tokens_in_limit,
        model_tokens_out_limit=tokens_out_limit,
        model_cost_limit_usd=Decimal(cost_limit_usd),
    )
    run = _run(repo, clock)
    table = pricing or PricingTable(
        version="v1",
        prices={
            ("fake", "echo"): ModelPrice(
                input_per_1k_usd=Decimal("1.0"),
                output_per_1k_usd=Decimal("2.0"),
            )
        },
    )
    service = BudgetService(repo, clock, settings, pricing=table)
    return clock, repo, run, service, table


def test_pricing_table_parses_config_computes_cost_and_rejects_bad_config():
    default = PricingTable.default()
    assert default.version == "local-free-v1"
    assert default.compute_cost("fake", "echo", 1000, 1000) == Decimal("0")

    table = pricing_from_json(
        '{"version": "price-v1", "default": {"input_per_1k_usd": "0", '
        '"output_per_1k_usd": "0"}, "models": {'
        '"fake/echo": {"input_per_1k_usd": "0.50", "output_per_1k_usd": "1.50"}}}'
    )
    assert table.version == "price-v1"
    assert table.compute_cost("fake", "echo", 1000, 2000) == Decimal("3.5")
    assert table.compute_cost("fake", "echo", 1, 1) == Decimal("0.002000")
    assert table.compute_cost("other", "model", 1000, 1000) == Decimal("0")
    assert table.price_for("fake", "echo") == ModelPrice(
        input_per_1k_usd=Decimal("0.50"), output_per_1k_usd=Decimal("1.50")
    )

    configured_default = pricing_from_json(
        '{"version": "v2", "default": {"input_per_1k_usd": "0.1", '
        '"output_per_1k_usd": "0.2"}, "models": {}}'
    )
    assert configured_default.compute_cost("unknown", "m", 1000, 500) == Decimal(
        "0.2"
    )

    for raw in (
        "not-json",
        "[]",
        '{"models": {}}',
        '{"version": "  "}',
        '{"version": "v1", "models": []}',
        '{"version": "v1", "models": {"badkey": '
        '{"input_per_1k_usd": "1", "output_per_1k_usd": "1"}}}',
        '{"version": "v1", "models": {"a/b": '
        '{"input_per_1k_usd": "-1", "output_per_1k_usd": "1"}}}',
        '{"version": "v1", "models": {"a/b": '
        '{"input_per_1k_usd": "NaN", "output_per_1k_usd": "1"}}}',
        '{"version": "v1", "models": {"a/b": '
        '{"input_per_1k_usd": "x", "output_per_1k_usd": "1"}}}',
        '{"version": "v1", "models": {"a/b": {"input_per_1k_usd": "1"}}}',
    ):
        with pytest.raises(ValueError):
            pricing_from_json(raw)
    assert pricing_from_json(None).version == "local-free-v1"
    assert pricing_from_json("").version == "local-free-v1"


def test_budget_defaults_precheck_and_exact_accounting():
    clock, repo, run, service, _ = _env()

    budget = service.ensure_budget(run.id)
    assert budget.run_id == run.id
    assert budget.tokens_in_limit == 100
    assert budget.tokens_out_limit == 50
    assert budget.cost_limit_usd == Decimal("1.0")
    assert budget.tokens_in_used == 0
    assert budget.tokens_out_used == 0
    assert budget.cost_used_usd == Decimal("0")
    assert budget.overruns == 0
    assert service.ensure_budget(run.id) == budget
    with pytest.raises(RunNotFound):
        service.ensure_budget(str(uuid.uuid4()))

    allowed = service.check_before_call(
        run.id,
        provider="fake",
        model="echo",
        estimated_input_tokens=60,
        requested_output_tokens=20,
    )
    assert allowed.allowed is True
    assert allowed.reason_code is None and allowed.detail is None
    assert allowed.estimated_cost_usd == Decimal("0.1")

    for kwargs, detail in (
        ({"estimated_input_tokens": 101}, "tokens_in_limit"),
        ({"requested_output_tokens": 51}, "tokens_out_limit"),
    ):
        payload = {
            "provider": "fake",
            "model": "echo",
            "estimated_input_tokens": 0,
            "requested_output_tokens": 0,
        }
        payload.update(kwargs)
        denied = service.check_before_call(run.id, **payload)
        assert denied.allowed is False
        assert denied.reason_code == "budget_exceeded"
        assert denied.detail == detail

    first = service.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=60,
        completion_tokens=20,
        outcome="succeeded",
    )
    assert isinstance(first, ModelCall)
    assert first.run_id == run.id
    assert first.provider == "fake" and first.model == "echo"
    assert first.pricing_version == "v1"
    assert first.prompt_tokens == 60 and first.completion_tokens == 20
    assert first.cost_usd == Decimal("0.1")
    assert first.tokens_unknown is False
    assert first.outcome == "succeeded"
    assert first.created_at == clock.now()
    after_first = repo.get_run_budget(run.id)
    assert after_first is not None
    assert after_first.tokens_in_used == 60
    assert after_first.tokens_out_used == 20
    assert after_first.cost_used_usd == Decimal("0.1")
    assert after_first.overruns == 0

    clock.advance(1)
    second = service.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=40,
        completion_tokens=30,
        outcome="succeeded",
    )
    assert second.cost_usd == Decimal("0.1")
    after_second = service.get_budget(run.id)
    assert after_second is not None
    assert after_second.tokens_in_used == 100
    assert after_second.tokens_out_used == 50
    assert after_second.cost_used_usd == Decimal("0.2")
    assert after_second.overruns == 0
    assert [call.id for call in service.list_model_calls(run_id=run.id)] == [
        first.id,
        second.id,
    ]

    next_call = service.check_before_call(
        run.id,
        provider="fake",
        model="echo",
        estimated_input_tokens=1,
        requested_output_tokens=0,
    )
    assert next_call.allowed is False and next_call.detail == "tokens_in_limit"

    with pytest.raises(InvalidRequest):
        service.record_usage(
            run.id,
            attempt_token=str(uuid.uuid4()),
            provider="fake",
            model="echo",
            prompt_tokens=-1,
            completion_tokens=1,
        )
    with pytest.raises(InvalidRequest):
        service.check_before_call(run.id, estimated_input_tokens=-1)


def test_cost_precheck_uses_pricing_and_rejects_over_limit():
    clock, repo, run, service, _ = _env(cost_limit_usd="0.05")
    denied = service.check_before_call(
        run.id,
        provider="fake",
        model="echo",
        estimated_input_tokens=60,
        requested_output_tokens=20,
    )
    assert denied.allowed is False
    assert denied.detail == "cost_limit_usd"
    assert denied.estimated_cost_usd == Decimal("0.1")

    # Zero-cost local pricing is allowed even with a zero cost limit.
    clock2 = FakeClock()
    repo2 = InMemoryRepository()
    run2 = _run(repo2, clock2)
    settings2 = Settings(model_cost_limit_usd=Decimal("0"))
    local = BudgetService(repo2, clock2, settings2, pricing=PricingTable.default())
    decision = local.check_before_call(
        run2.id,
        provider="local",
        model="free",
        estimated_input_tokens=100,
        requested_output_tokens=100,
    )
    assert decision.allowed is True and decision.estimated_cost_usd == Decimal("0")


def test_overrun_increments_and_unknown_usage_is_never_zero():
    clock, repo, run, service, table = _env(
        tokens_in_limit=50, tokens_out_limit=20, cost_limit_usd="0.05"
    )

    first = service.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=40,
        completion_tokens=15,
        outcome="succeeded",
    )
    assert first.cost_usd == Decimal("0.07")
    budget = repo.get_run_budget(run.id)
    assert budget is not None
    assert budget.cost_used_usd == Decimal("0.07")
    assert budget.overruns == 1

    second = service.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=20,
        completion_tokens=10,
        outcome="succeeded",
    )
    assert second.cost_usd == Decimal("0.04")
    budget = repo.get_run_budget(run.id)
    assert budget is not None
    assert budget.tokens_in_used == 60
    assert budget.tokens_out_used == 25
    assert budget.cost_used_usd == Decimal("0.11")
    assert budget.overruns == 2

    unknown = service.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=None,
        completion_tokens=None,
        outcome="succeeded",
    )
    assert unknown.tokens_unknown is True
    assert unknown.prompt_tokens is None and unknown.completion_tokens is None
    assert unknown.cost_usd is None
    assert unknown.cost_usd is not Decimal("0")
    assert unknown.pricing_version == "v1"
    budget = repo.get_run_budget(run.id)
    assert budget is not None
    assert budget.tokens_in_used == 60
    assert budget.tokens_out_used == 25
    assert budget.cost_used_usd == Decimal("0.11")
    assert budget.overruns == 2

    partial = service.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=5,
        completion_tokens=None,
        outcome="failed",
    )
    assert partial.tokens_unknown is True
    assert partial.prompt_tokens == 5 and partial.completion_tokens is None
    assert partial.cost_usd is None
    assert repo.get_run_budget(run.id).overruns == 2

    later_table = PricingTable(
        version="v2",
        prices={
            ("fake", "echo"): ModelPrice(
                input_per_1k_usd=Decimal("2.0"),
                output_per_1k_usd=Decimal("4.0"),
            )
        },
    )
    later = BudgetService(repo, clock, Settings(), pricing=later_table)
    newer = later.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=10,
        completion_tokens=5,
        outcome="succeeded",
    )
    assert newer.pricing_version == "v2"
    assert newer.cost_usd == Decimal("0.04")
    old = repo.get_model_call(first.id)
    assert old is not None
    assert old.pricing_version == "v1"
    assert old.cost_usd == Decimal("0.07")
    assert repo.get_model_call(unknown.id).cost_usd is None


def test_budget_repository_roundtrip_duplicate_and_listing():
    clock = FakeClock()
    repo = InMemoryRepository()
    run = _run(repo, clock)
    budget = RunBudget(
        run_id=run.id,
        tokens_in_limit=10,
        tokens_out_limit=5,
        cost_limit_usd=Decimal("1.5"),
    )
    created = repo.create_run_budget(budget)
    assert created == budget
    assert repo.get_run_budget(run.id) == budget
    assert repo.get_run_budget("missing") is None
    with pytest.raises(BudgetExists):
        repo.create_run_budget(budget)

    call = ModelCall(
        id=str(uuid.uuid4()),
        run_id=run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        pricing_version="v1",
        prompt_tokens=3,
        completion_tokens=2,
        cost_usd=Decimal("0.001"),
        tokens_unknown=False,
        outcome="succeeded",
        created_at=clock.now(),
    )
    stored = repo.record_model_call(
        call,
        tokens_in_delta=3,
        tokens_out_delta=2,
        cost_delta=Decimal("0.001"),
        check_overrun=True,
    )
    assert stored == call
    assert repo.get_model_call(call.id) == call
    assert repo.list_model_calls(run_id=run.id) == [call]
    assert repo.list_model_calls(run_id="other") == []
    after = repo.get_run_budget(run.id)
    assert after is not None
    assert after.tokens_in_used == 3 and after.tokens_out_used == 2
    assert after.cost_used_usd == Decimal("0.001")
    assert after.overruns == 0
