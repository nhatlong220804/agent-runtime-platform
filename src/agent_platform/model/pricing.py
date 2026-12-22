"""Versioned model pricing config (M4-T11).

`pricing_version` names the pricing table/config used at call time so a recorded cost stays
reproducible when prices change later. Costs are USD per 1,000 tokens; the default table is
local/free (zero cost for any provider/model) with version `local-free-v1`.

`MODEL_PRICING_JSON` schema:
    {"version": "price-v1",
     "default": {"input_per_1k_usd": "0", "output_per_1k_usd": "0"},
     "models": {"fake/echo": {"input_per_1k_usd": "0.50", "output_per_1k_usd": "1.50"}}}
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ZERO = Decimal("0")
COST_QUANTUM = Decimal("0.000001")
DEFAULT_PRICING_VERSION = "local-free-v1"


@dataclass(frozen=True)
class ModelPrice:
    input_per_1k_usd: Decimal
    output_per_1k_usd: Decimal


@dataclass(frozen=True)
class PricingTable:
    version: str
    prices: dict[tuple[str, str], ModelPrice] = field(default_factory=dict)
    default_price: ModelPrice = ModelPrice(ZERO, ZERO)

    @classmethod
    def default(cls) -> PricingTable:
        return cls(version=DEFAULT_PRICING_VERSION)

    def price_for(self, provider: str, model: str) -> ModelPrice:
        return self.prices.get((provider, model), self.default_price)

    def compute_cost(
        self,
        provider: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        price = self.price_for(provider, model)
        cost = (
            Decimal(prompt_tokens) / Decimal(1000) * price.input_per_1k_usd
            + Decimal(completion_tokens) / Decimal(1000) * price.output_per_1k_usd
        )
        return cost.quantize(COST_QUANTUM, rounding=ROUND_HALF_UP)


def _parse_decimal(value: object, field_name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(f"{field_name} must be a non-negative decimal")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{field_name} must be a decimal") from exc
    if not parsed.is_finite() or parsed < ZERO:
        raise ValueError(f"{field_name} must be a finite non-negative decimal")
    return parsed


def _parse_price(value: object, label: str) -> ModelPrice:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    allowed = {"input_per_1k_usd", "output_per_1k_usd"}
    if set(value) != allowed:
        raise ValueError(f"{label} must contain input_per_1k_usd and output_per_1k_usd")
    return ModelPrice(
        input_per_1k_usd=_parse_decimal(
            value["input_per_1k_usd"], f"{label}.input_per_1k_usd"
        ),
        output_per_1k_usd=_parse_decimal(
            value["output_per_1k_usd"], f"{label}.output_per_1k_usd"
        ),
    )


def pricing_from_json(raw: str | None) -> PricingTable:
    """Build a pricing table from the optional MODEL_PRICING_JSON string."""
    if raw is None or raw.strip() == "":
        return PricingTable.default()
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("pricing config must be valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("pricing config must be a JSON object")
    version = parsed.get("version")
    if not isinstance(version, str) or not version.strip() or len(version) > 64:
        raise ValueError("pricing config version must be a non-empty string")
    default_price = (
        _parse_price(parsed["default"], "default")
        if "default" in parsed
        else ModelPrice(ZERO, ZERO)
    )
    models = parsed.get("models", {})
    if not isinstance(models, dict):
        raise ValueError("pricing config models must be an object")
    prices: dict[tuple[str, str], ModelPrice] = {}
    for key, value in models.items():
        if not isinstance(key, str) or key.count("/") != 1:
            raise ValueError("pricing model keys must be 'provider/model'")
        provider, model = key.split("/", 1)
        if not provider.strip() or not model.strip():
            raise ValueError("pricing model keys must be 'provider/model'")
        prices[(provider, model)] = _parse_price(value, f"models.{key}")
    return PricingTable(
        version=version.strip(),
        prices=prices,
        default_price=default_price,
    )


__all__ = [
    "DEFAULT_PRICING_VERSION",
    "ModelPrice",
    "PricingTable",
    "pricing_from_json",
]
