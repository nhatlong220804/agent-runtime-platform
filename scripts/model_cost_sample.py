#!/usr/bin/env python3
"""Deterministic in-memory model budget/cost sample for `reports/model_cost.md`.

Uses only `FakeModelProvider` + in-memory repository/FakeClock and sequential UUIDs so two runs
produce byte-identical JSON. No paid model API is called.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent_platform.config import Settings  # noqa: E402
from agent_platform.db.memory import InMemoryRepository  # noqa: E402
from agent_platform.domain.clock import FakeClock  # noqa: E402
from agent_platform.model.budgets import BudgetService  # noqa: E402
from agent_platform.model.gateway import FakeModelProvider, ModelGateway  # noqa: E402
from agent_platform.model.pricing import ModelPrice, PricingTable  # noqa: E402
from agent_platform.service.runs import RunService  # noqa: E402

PRICING = PricingTable(
    version="v1",
    prices={
        ("fake", "echo"): ModelPrice(
            input_per_1k_usd=Decimal("1.0"),
            output_per_1k_usd=Decimal("2.0"),
        )
    },
)


class _SequentialUUID:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> uuid.UUID:
        self.value += 1
        return uuid.UUID(int=self.value)


@contextmanager
def deterministic_uuids() -> Iterator[None]:
    original = uuid.uuid4
    uuid.uuid4 = _SequentialUUID()  # type: ignore[assignment]
    try:
        yield
    finally:
        uuid.uuid4 = original  # type: ignore[assignment]


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.000001")))


def _usage(prompt_tokens: int | None, completion_tokens: int | None) -> dict[str, int | None]:
    return {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens}


def _run_scenario(
    name: str,
    description: str,
    *,
    tokens_in_limit: int,
    tokens_out_limit: int,
    cost_limit_usd: str,
    prompt: str,
    max_output_tokens: int,
    text: str,
    usage_in: int | None,
    usage_out: int | None,
) -> dict[str, Any]:
    repo = InMemoryRepository()
    clock = FakeClock()
    settings = Settings(
        model_tokens_in_limit=tokens_in_limit,
        model_tokens_out_limit=tokens_out_limit,
        model_cost_limit_usd=Decimal(cost_limit_usd),
    )
    provider = FakeModelProvider()
    provider.set_response(
        "fake",
        "echo",
        text=text,
        prompt_tokens=usage_in,
        completion_tokens=usage_out,
    )
    budgets = BudgetService(repo, clock, settings, pricing=PRICING)
    gateway = ModelGateway(
        repo,
        clock,
        settings,
        pricing=PRICING,
        provider=provider,
        budget_service=budgets,
    )
    runs = RunService(repo, clock, settings)
    run = runs.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": name},
        idempotency_key=f"model-cost-{name}",
        timeout_seconds=30,
        max_attempts=3,
    ).run
    claimed = runs.claim(run.id, worker_id="worker-model-cost")
    assert claimed is not None and claimed.attempt_token is not None
    result = gateway.generate(
        run_id=run.id,
        attempt_token=str(claimed.attempt_token),
        provider="fake",
        model="echo",
        prompt=prompt,
        max_output_tokens=max_output_tokens,
    )
    budget = budgets.ensure_budget(run.id)
    calls = repo.list_model_calls(run_id=run.id)
    assert len(calls) == 1
    call = calls[0]
    return {
        "name": name,
        "description": description,
        "limits": {
            "tokens_in_limit": tokens_in_limit,
            "tokens_out_limit": tokens_out_limit,
            "cost_limit_usd": cost_limit_usd,
        },
        "request": {
            "provider": "fake",
            "model": "echo",
            "prompt_utf8_bytes": len(prompt.encode("utf-8")),
            "estimated_input_tokens": (len(prompt.encode("utf-8")) + 3) // 4 or 1,
            "max_output_tokens": max_output_tokens,
        },
        "provider": {
            "name": "fake",
            "calls": len(provider.calls),
            "returned_text": text,
            "usage": _usage(usage_in, usage_out),
        },
        "result": {
            "outcome": result.outcome,
            "called": result.called,
            "overrun": result.overrun,
            "detail": result.detail,
            "text": result.text,
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "cost_usd": _money(result.cost_usd),
            "tokens_unknown": result.tokens_unknown,
        },
        "model_call": {
            "outcome": call.outcome,
            "provider": call.provider,
            "model": call.model,
            "pricing_version": call.pricing_version,
            "prompt_tokens": call.prompt_tokens,
            "completion_tokens": call.completion_tokens,
            "cost_usd": _money(call.cost_usd),
            "tokens_unknown": call.tokens_unknown,
        },
        "budget": {
            "tokens_in_used": budget.tokens_in_used,
            "tokens_out_used": budget.tokens_out_used,
            "cost_used_usd": _money(budget.cost_used_usd),
            "overruns": budget.overruns,
        },
    }


def build_model_cost_sample() -> dict[str, Any]:
    with deterministic_uuids():
        scenarios = [
            _run_scenario(
                "inside_budget",
                "known usage inside all limits; exact accounting",
                tokens_in_limit=100,
                tokens_out_limit=50,
                cost_limit_usd="1.0",
                prompt="hello",
                max_output_tokens=20,
                text="ok",
                usage_in=60,
                usage_out=20,
            ),
            _run_scenario(
                "precheck_refuse_tokens_in",
                "estimated input tokens exceed limit; provider not called",
                tokens_in_limit=5,
                tokens_out_limit=50,
                cost_limit_usd="1.0",
                prompt="x" * 40,
                max_output_tokens=10,
                text="never",
                usage_in=0,
                usage_out=0,
            ),
            _run_scenario(
                "precheck_refuse_output_tokens",
                "requested max_output_tokens exceed limit; provider not called",
                tokens_in_limit=100,
                tokens_out_limit=5,
                cost_limit_usd="1.0",
                prompt="hi",
                max_output_tokens=20,
                text="never",
                usage_in=0,
                usage_out=0,
            ),
            _run_scenario(
                "precheck_refuse_cost",
                "estimated cost from pricing v1 exceeds USD limit; provider not called",
                tokens_in_limit=100,
                tokens_out_limit=50,
                cost_limit_usd="0.01",
                prompt="hi",
                max_output_tokens=20,
                text="never",
                usage_in=0,
                usage_out=0,
            ),
            _run_scenario(
                "post_overrun_tokens_out",
                "provider returns known usage over output limit; text withheld, overruns=1",
                tokens_in_limit=100,
                tokens_out_limit=50,
                cost_limit_usd="10.0",
                prompt="hi",
                max_output_tokens=20,
                text="answer",
                usage_in=80,
                usage_out=60,
            ),
            _run_scenario(
                "post_overrun_cost",
                "provider returns known usage over USD limit; text withheld, overruns=1",
                tokens_in_limit=1000,
                tokens_out_limit=1000,
                cost_limit_usd="0.1",
                prompt="hi",
                max_output_tokens=20,
                text="answer",
                usage_in=80,
                usage_out=60,
            ),
            _run_scenario(
                "tokens_unknown_missing",
                "provider omits both usage fields; text returned, cost NULL, budget unchanged",
                tokens_in_limit=100,
                tokens_out_limit=50,
                cost_limit_usd="1.0",
                prompt="hi",
                max_output_tokens=10,
                text="unmetered",
                usage_in=None,
                usage_out=None,
            ),
            _run_scenario(
                "tokens_unknown_partial",
                "provider omits completion usage; still unknown, cost NULL, budget unchanged",
                tokens_in_limit=100,
                tokens_out_limit=50,
                cost_limit_usd="1.0",
                prompt="hi",
                max_output_tokens=10,
                text="partial",
                usage_in=10,
                usage_out=None,
            ),
        ]
        return {
            "provider_mode": "deterministic FakeModelProvider (no paid API call)",
            "pricing": {
                "version": PRICING.version,
                "unit": "USD per 1,000 tokens",
                "input_per_1k_usd": "1.0",
                "output_per_1k_usd": "2.0",
                "cost_quantum": "0.000001",
                "formula": "quantize6((prompt_tokens*1.0 + completion_tokens*2.0) / 1000)",
            },
            "scenarios": scenarios,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=None, help="write JSON sample to this path")
    args = parser.parse_args()
    payload = json.dumps(build_model_cost_sample(), indent=2, sort_keys=True)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")
        print(f"wrote {output}")
    else:
        print(payload)


if __name__ == "__main__":
    main()
