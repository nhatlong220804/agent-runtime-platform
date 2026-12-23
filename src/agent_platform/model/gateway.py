"""Model gateway wrapper: budget pre-check, provider call, honest post-accounting (M4-T12)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from ..config import Settings
from ..domain.clock import Clock, SystemClock
from ..domain.errors import InvalidRequest
from .budgets import BudgetService
from .pricing import PricingTable, pricing_from_json
from .providers import (
    MAX_OUTPUT_TOKENS,
    MAX_PROMPT_BYTES,
    FakeModelProvider,
    ModelProvider,
    ModelProviderError,
    ModelRequest,
    ModelResponse,
    OpenAICompatibleProvider,
    default_model_provider,
    estimate_input_tokens,
)

OUTCOME_SUCCEEDED = "succeeded"
OUTCOME_BUDGET_EXCEEDED = "budget_exceeded"
OUTCOME_TOKENS_UNKNOWN = "tokens_unknown"
OUTCOME_PROVIDER_ERROR = "provider_error"


@dataclass(frozen=True)
class ModelGatewayResult:
    outcome: str
    text: str | None
    provider: str
    model: str
    model_call_id: str
    pricing_version: str
    prompt_tokens: int | None
    completion_tokens: int | None
    cost_usd: Decimal | None
    tokens_unknown: bool
    called: bool
    overrun: bool
    reason_code: str | None = None
    detail: str | None = None


class ModelGateway:
    def __init__(
        self,
        repository: Any,
        clock: Clock | None = None,
        settings: Settings | None = None,
        *,
        pricing: PricingTable | None = None,
        provider: ModelProvider | None = None,
        budget_service: BudgetService | None = None,
    ) -> None:
        self.repo = repository
        self.clock = clock or SystemClock()
        self.settings = settings or Settings()
        self.pricing = pricing or pricing_from_json(self.settings.model_pricing_json)
        self.budgets = budget_service or BudgetService(
            repository, self.clock, self.settings, pricing=self.pricing
        )
        self.provider = provider or default_model_provider(self.settings)

    @staticmethod
    def _validate(
        *,
        provider: Any,
        model: Any,
        prompt: Any,
        max_output_tokens: Any,
        attempt_token: Any,
    ) -> tuple[str, str, str, int | None, str]:
        if not isinstance(provider, str) or not provider.strip() or len(provider) > 100:
            raise InvalidRequest(
                "provider must be a non-empty string of at most 100 characters"
            )
        if not isinstance(model, str) or not model.strip() or len(model) > 100:
            raise InvalidRequest(
                "model must be a non-empty string of at most 100 characters"
            )
        if not isinstance(prompt, str) or not prompt.strip():
            raise InvalidRequest("prompt must be a non-empty string")
        if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
            raise InvalidRequest(f"prompt exceeds {MAX_PROMPT_BYTES} bytes")
        if max_output_tokens is not None and (
            isinstance(max_output_tokens, bool)
            or not isinstance(max_output_tokens, int)
            or not 1 <= max_output_tokens <= MAX_OUTPUT_TOKENS
        ):
            raise InvalidRequest(
                f"max_output_tokens must be an integer in 1..{MAX_OUTPUT_TOKENS}"
            )
        try:
            canonical_token = str(uuid.UUID(str(attempt_token)))
        except (ValueError, AttributeError, TypeError) as exc:
            raise InvalidRequest("attempt_token must be a UUID") from exc
        return (
            provider.strip(),
            model.strip(),
            prompt,
            max_output_tokens,
            canonical_token,
        )

    def generate(
        self,
        *,
        run_id: str,
        attempt_token: str,
        provider: str,
        model: str,
        prompt: str,
        max_output_tokens: int | None = None,
    ) -> ModelGatewayResult:
        provider_name, model_name, prompt, max_output, token = self._validate(
            provider=provider,
            model=model,
            prompt=prompt,
            max_output_tokens=max_output_tokens,
            attempt_token=attempt_token,
        )
        estimated_input = estimate_input_tokens(prompt)
        decision = self.budgets.check_before_call(
            run_id,
            provider=provider_name,
            model=model_name,
            estimated_input_tokens=estimated_input,
            requested_output_tokens=max_output or 0,
        )
        if not decision.allowed:
            call = self.budgets.record_refusal(
                run_id,
                attempt_token=token,
                provider=provider_name,
                model=model_name,
                outcome=OUTCOME_BUDGET_EXCEEDED,
            )
            return ModelGatewayResult(
                outcome=OUTCOME_BUDGET_EXCEEDED,
                text=None,
                provider=provider_name,
                model=model_name,
                model_call_id=call.id,
                pricing_version=call.pricing_version,
                prompt_tokens=None,
                completion_tokens=None,
                cost_usd=None,
                tokens_unknown=False,
                called=False,
                overrun=False,
                reason_code="budget_exceeded",
                detail=decision.detail,
            )

        request = ModelRequest(
            provider=provider_name,
            model=model_name,
            prompt=prompt,
            max_output_tokens=max_output,
        )
        try:
            response = self.provider.complete(request)
        except Exception:
            call = self.budgets.record_usage(
                run_id,
                attempt_token=token,
                provider=provider_name,
                model=model_name,
                prompt_tokens=None,
                completion_tokens=None,
                outcome=OUTCOME_PROVIDER_ERROR,
            )
            return ModelGatewayResult(
                outcome=OUTCOME_PROVIDER_ERROR,
                text=None,
                provider=provider_name,
                model=model_name,
                model_call_id=call.id,
                pricing_version=call.pricing_version,
                prompt_tokens=None,
                completion_tokens=None,
                cost_usd=None,
                tokens_unknown=True,
                called=True,
                overrun=False,
                reason_code="provider_error",
                detail="provider_call_failed",
            )

        prompt_tokens = response.prompt_tokens
        completion_tokens = response.completion_tokens
        if prompt_tokens is None or completion_tokens is None:
            call = self.budgets.record_usage(
                run_id,
                attempt_token=token,
                provider=provider_name,
                model=model_name,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                outcome=OUTCOME_TOKENS_UNKNOWN,
            )
            return ModelGatewayResult(
                outcome=OUTCOME_TOKENS_UNKNOWN,
                text=response.text,
                provider=provider_name,
                model=model_name,
                model_call_id=call.id,
                pricing_version=call.pricing_version,
                prompt_tokens=call.prompt_tokens,
                completion_tokens=call.completion_tokens,
                cost_usd=None,
                tokens_unknown=True,
                called=True,
                overrun=False,
            )

        budget = self.budgets.ensure_budget(run_id)
        cost = self.pricing.compute_cost(
            provider_name, model_name, prompt_tokens, completion_tokens
        )
        overrun_detail = self.budgets.overrun_detail(
            budget,
            tokens_in_delta=prompt_tokens,
            tokens_out_delta=completion_tokens,
            cost_delta=cost,
        )
        exceeded = overrun_detail is not None
        call = self.budgets.record_usage(
            run_id,
            attempt_token=token,
            provider=provider_name,
            model=model_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            outcome=OUTCOME_BUDGET_EXCEEDED if exceeded else OUTCOME_SUCCEEDED,
        )
        if exceeded:
            return ModelGatewayResult(
                outcome=OUTCOME_BUDGET_EXCEEDED,
                text=None,
                provider=provider_name,
                model=model_name,
                model_call_id=call.id,
                pricing_version=call.pricing_version,
                prompt_tokens=call.prompt_tokens,
                completion_tokens=call.completion_tokens,
                cost_usd=call.cost_usd,
                tokens_unknown=False,
                called=True,
                overrun=True,
                reason_code="budget_exceeded",
                detail=overrun_detail,
            )
        return ModelGatewayResult(
            outcome=OUTCOME_SUCCEEDED,
            text=response.text,
            provider=provider_name,
            model=model_name,
            model_call_id=call.id,
            pricing_version=call.pricing_version,
            prompt_tokens=call.prompt_tokens,
            completion_tokens=call.completion_tokens,
            cost_usd=call.cost_usd,
            tokens_unknown=False,
            called=True,
            overrun=False,
        )


__all__ = [
    "FakeModelProvider",
    "MAX_OUTPUT_TOKENS",
    "MAX_PROMPT_BYTES",
    "ModelGateway",
    "ModelGatewayResult",
    "ModelProvider",
    "ModelProviderError",
    "ModelRequest",
    "ModelResponse",
    "OpenAICompatibleProvider",
    "OUTCOME_BUDGET_EXCEEDED",
    "OUTCOME_PROVIDER_ERROR",
    "OUTCOME_SUCCEEDED",
    "OUTCOME_TOKENS_UNKNOWN",
    "default_model_provider",
    "estimate_input_tokens",
]
