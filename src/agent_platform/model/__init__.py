"""Model budgets, pricing, providers and gateway package (M4)."""

from .budgets import BudgetService
from .contracts import BudgetDecision, ModelCall, RunBudget
from .gateway import ModelGateway, ModelGatewayResult
from .pricing import ModelPrice, PricingTable, pricing_from_json
from .providers import (
    FakeModelProvider,
    ModelProviderError,
    ModelRequest,
    ModelResponse,
    OpenAICompatibleProvider,
    estimate_input_tokens,
)

__all__ = [
    "BudgetDecision",
    "BudgetService",
    "FakeModelProvider",
    "ModelCall",
    "ModelGateway",
    "ModelGatewayResult",
    "ModelPrice",
    "ModelProviderError",
    "ModelRequest",
    "ModelResponse",
    "OpenAICompatibleProvider",
    "PricingTable",
    "RunBudget",
    "estimate_input_tokens",
    "pricing_from_json",
]
