"""M4-T12 run budget read API."""

from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter
from pydantic import BaseModel

from ..model.budgets import BudgetService
from ..model.contracts import RunBudget

MONEY_QUANTUM = Decimal("0.000001")
ZERO = Decimal("0")


def _money(value: Decimal) -> str:
    return str(value.quantize(MONEY_QUANTUM))


class BudgetOut(BaseModel):
    run_id: str
    tokens_in_limit: int
    tokens_out_limit: int
    cost_limit_usd: str
    tokens_in_used: int
    tokens_out_used: int
    cost_used_usd: str
    overruns: int
    tokens_in_remaining: int
    tokens_out_remaining: int
    cost_remaining_usd: str
    tokens_in_exceeded: bool
    tokens_out_exceeded: bool
    cost_exceeded: bool


def to_budget_out(budget: RunBudget) -> BudgetOut:
    cost_remaining = max(ZERO, budget.cost_limit_usd - budget.cost_used_usd)
    return BudgetOut(
        run_id=budget.run_id,
        tokens_in_limit=budget.tokens_in_limit,
        tokens_out_limit=budget.tokens_out_limit,
        cost_limit_usd=_money(budget.cost_limit_usd),
        tokens_in_used=budget.tokens_in_used,
        tokens_out_used=budget.tokens_out_used,
        cost_used_usd=_money(budget.cost_used_usd),
        overruns=budget.overruns,
        tokens_in_remaining=max(0, budget.tokens_in_limit - budget.tokens_in_used),
        tokens_out_remaining=max(0, budget.tokens_out_limit - budget.tokens_out_used),
        cost_remaining_usd=_money(cost_remaining),
        tokens_in_exceeded=budget.tokens_in_used > budget.tokens_in_limit,
        tokens_out_exceeded=budget.tokens_out_used > budget.tokens_out_limit,
        cost_exceeded=budget.cost_used_usd > budget.cost_limit_usd,
    )


def build_budgets_router(*, service: BudgetService) -> APIRouter:
    router = APIRouter()

    @router.get("/runs/{run_id}/budget", response_model=BudgetOut)
    def get_budget(run_id: str) -> BudgetOut:
        return to_budget_out(service.ensure_budget(run_id))

    return router
