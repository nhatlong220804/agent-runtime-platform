"""Run budget pre-check and post-call accounting (M4-T11)."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from ..config import Settings
from ..domain.clock import Clock, SystemClock
from ..domain.errors import BudgetExists, InvalidRequest, RunNotFound
from .contracts import BudgetDecision, ModelCall, RunBudget
from .pricing import PricingTable

ZERO = Decimal("0")
MAX_TOKENS = 10_000_000


def _validate_nonnegative_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidRequest(f"{name} must be a non-negative integer")
    return value


def _validate_token_count(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
        or value > MAX_TOKENS
    ):
        raise InvalidRequest(f"{name} must be null or an integer in 0..{MAX_TOKENS}")
    return value


class BudgetService:
    def __init__(
        self,
        repository: Any,
        clock: Clock | None = None,
        settings: Settings | None = None,
        pricing: PricingTable | None = None,
    ) -> None:
        self.repo = repository
        self.clock = clock or SystemClock()
        self.settings = settings or Settings()
        self.pricing = pricing or PricingTable.default()

    def get_budget(self, run_id: str) -> RunBudget | None:
        return self.repo.get_run_budget(run_id)

    def ensure_budget(self, run_id: str) -> RunBudget:
        existing = self.repo.get_run_budget(run_id)
        if existing is not None:
            return existing
        if self.repo.get_run(run_id) is None:
            raise RunNotFound(f"run {run_id} not found")
        budget = RunBudget(
            run_id=run_id,
            tokens_in_limit=self.settings.model_tokens_in_limit,
            tokens_out_limit=self.settings.model_tokens_out_limit,
            cost_limit_usd=self.settings.model_cost_limit_usd,
        )
        try:
            return self.repo.create_run_budget(budget)
        except BudgetExists:
            existing = self.repo.get_run_budget(run_id)
            if existing is not None:
                return existing
            raise

    def list_model_calls(self, *, run_id: str | None = None) -> list[ModelCall]:
        return self.repo.list_model_calls(run_id=run_id)

    def check_before_call(
        self,
        run_id: str,
        *,
        provider: str | None = None,
        model: str | None = None,
        estimated_input_tokens: int = 0,
        requested_output_tokens: int = 0,
    ) -> BudgetDecision:
        estimated_input = _validate_nonnegative_int(
            estimated_input_tokens, "estimated_input_tokens"
        )
        requested_output = _validate_nonnegative_int(
            requested_output_tokens, "requested_output_tokens"
        )
        budget = self.ensure_budget(run_id)
        detail: str | None = None
        if budget.tokens_in_used + estimated_input > budget.tokens_in_limit:
            detail = "tokens_in_limit"
        elif budget.tokens_out_used + requested_output > budget.tokens_out_limit:
            detail = "tokens_out_limit"
        estimated_cost: Decimal | None = None
        if provider is not None and model is not None:
            estimated_cost = self.pricing.compute_cost(
                provider, model, estimated_input, requested_output
            )
            if (
                detail is None
                and budget.cost_used_usd + estimated_cost > budget.cost_limit_usd
            ):
                detail = "cost_limit_usd"
        if detail is not None:
            return BudgetDecision(
                allowed=False,
                reason_code="budget_exceeded",
                detail=detail,
                budget=budget,
                estimated_cost_usd=estimated_cost,
            )
        return BudgetDecision(
            allowed=True,
            reason_code=None,
            detail=None,
            budget=budget,
            estimated_cost_usd=estimated_cost,
        )

    def record_usage(
        self,
        run_id: str,
        *,
        attempt_token: str,
        provider: str,
        model: str,
        prompt_tokens: int | None,
        completion_tokens: int | None,
        outcome: str = "succeeded",
    ) -> ModelCall:
        if not isinstance(provider, str) or not provider.strip() or len(provider) > 100:
            raise InvalidRequest(
                "provider must be a non-empty string of at most 100 characters"
            )
        if not isinstance(model, str) or not model.strip() or len(model) > 100:
            raise InvalidRequest(
                "model must be a non-empty string of at most 100 characters"
            )
        if not isinstance(outcome, str) or not outcome.strip() or len(outcome) > 32:
            raise InvalidRequest(
                "outcome must be a non-empty string of at most 32 characters"
            )
        prompt = _validate_token_count(prompt_tokens, "prompt_tokens")
        completion = _validate_token_count(completion_tokens, "completion_tokens")
        self.ensure_budget(run_id)
        tokens_unknown = prompt is None or completion is None
        if tokens_unknown:
            cost: Decimal | None = None
            tokens_in_delta = 0
            tokens_out_delta = 0
            cost_delta = ZERO
        else:
            assert prompt is not None and completion is not None
            cost = self.pricing.compute_cost(provider, model, prompt, completion)
            tokens_in_delta = prompt
            tokens_out_delta = completion
            cost_delta = cost
        call = ModelCall(
            id=str(uuid.uuid4()),
            run_id=run_id,
            attempt_token=str(attempt_token),
            provider=provider.strip(),
            model=model.strip(),
            pricing_version=self.pricing.version,
            prompt_tokens=prompt,
            completion_tokens=completion,
            cost_usd=cost,
            tokens_unknown=tokens_unknown,
            outcome=outcome.strip(),
            created_at=self.clock.now(),
        )
        return self.repo.record_model_call(
            call,
            tokens_in_delta=tokens_in_delta,
            tokens_out_delta=tokens_out_delta,
            cost_delta=cost_delta,
            check_overrun=not tokens_unknown,
        )


__all__ = ["BudgetService"]
