"""Model budget and call accounting contracts (M4-T11)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class RunBudget:
    run_id: str
    tokens_in_limit: int
    tokens_out_limit: int
    cost_limit_usd: Decimal
    tokens_in_used: int = 0
    tokens_out_used: int = 0
    cost_used_usd: Decimal = Decimal("0")
    overruns: int = 0


@dataclass(frozen=True)
class ModelCall:
    id: str
    run_id: str
    attempt_token: str
    provider: str
    model: str
    pricing_version: str
    prompt_tokens: int | None
    completion_tokens: int | None
    cost_usd: Decimal | None
    tokens_unknown: bool
    outcome: str
    created_at: datetime


@dataclass(frozen=True)
class BudgetDecision:
    allowed: bool
    reason_code: str | None
    detail: str | None
    budget: RunBudget
    estimated_cost_usd: Decimal | None = None


__all__ = ["BudgetDecision", "ModelCall", "RunBudget"]
