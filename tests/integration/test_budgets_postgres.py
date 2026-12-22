"""M4-T11 integration tests: budgets/model_calls migration and accounting on PostgreSQL."""

from __future__ import annotations

import os
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.model.budgets import BudgetService
from agent_platform.model.pricing import ModelPrice, PricingTable
from agent_platform.service.runs import RunService

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


def _truncate(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE model_calls, run_budgets, runs "
                "RESTART IDENTITY CASCADE"
            )
        )


def test_m4_budgets_migration_upgrade_downgrade_is_clean_on_postgres():
    cfg = _config()
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert {"run_budgets", "model_calls"} <= set(insp.get_table_names())
        budget_columns = {
            c["name"]: c for c in insp.get_columns("run_budgets")
        }
        assert set(budget_columns) == {
            "run_id",
            "tokens_in_limit",
            "tokens_out_limit",
            "cost_limit_usd",
            "tokens_in_used",
            "tokens_out_used",
            "cost_used_usd",
            "overruns",
        }
        assert budget_columns["run_id"]["nullable"] is False
        assert budget_columns["tokens_in_limit"]["nullable"] is False
        assert budget_columns["cost_limit_usd"]["nullable"] is False
        budget_fks = {
            fk["name"]: fk for fk in insp.get_foreign_keys("run_budgets")
        }
        assert budget_fks["fk_run_budgets_run_id_runs"]["referred_table"] == "runs"
        budget_checks = {
            ck["name"] for ck in insp.get_check_constraints("run_budgets")
        }
        assert {
            "ck_run_budgets_limits_nonnegative",
            "ck_run_budgets_usage_nonnegative",
        } <= budget_checks

        call_columns = {c["name"]: c for c in insp.get_columns("model_calls")}
        assert set(call_columns) == {
            "id",
            "run_id",
            "attempt_token",
            "provider",
            "model",
            "pricing_version",
            "prompt_tokens",
            "completion_tokens",
            "cost_usd",
            "tokens_unknown",
            "outcome",
            "created_at",
        }
        assert call_columns["prompt_tokens"]["nullable"] is True
        assert call_columns["completion_tokens"]["nullable"] is True
        assert call_columns["cost_usd"]["nullable"] is True
        assert call_columns["tokens_unknown"]["nullable"] is False
        call_fks = {
            fk["name"]: fk for fk in insp.get_foreign_keys("model_calls")
        }
        assert call_fks["fk_model_calls_run_id_runs"]["referred_table"] == "runs"
        call_indexes = {ix["name"] for ix in insp.get_indexes("model_calls")}
        assert "ix_model_calls_run_created" in call_indexes

        command.downgrade(cfg, "0008_m4_resume")
        insp = inspect(engine)
        assert "run_budgets" not in insp.get_table_names()
        assert "model_calls" not in insp.get_table_names()
        command.upgrade(cfg, "head")
        insp = inspect(engine)
        assert {"run_budgets", "model_calls"} <= set(insp.get_table_names())
    finally:
        try:
            command.upgrade(cfg, "head")
        finally:
            engine.dispose()


def test_budget_service_accounting_and_unknown_usage_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
        clock = FakeClock()
        settings = Settings(
            model_tokens_in_limit=50,
            model_tokens_out_limit=20,
            model_cost_limit_usd=Decimal("0.05"),
        )
        run = RunService(repo, clock, settings).create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "pg budget"},
            idempotency_key=f"pg-budget-{uuid.uuid4().hex[:10]}",
            timeout_seconds=30,
            max_attempts=3,
        ).run
        pricing = PricingTable(
            version="v1",
            prices={
                ("fake", "echo"): ModelPrice(
                    input_per_1k_usd=Decimal("1.0"),
                    output_per_1k_usd=Decimal("2.0"),
                )
            },
        )
        service = BudgetService(repo, clock, settings, pricing=pricing)

        budget = service.ensure_budget(run.id)
        assert repo.get_run_budget(run.id) == budget
        allowed = service.check_before_call(
            run.id,
            provider="fake",
            model="echo",
            estimated_input_tokens=40,
            requested_output_tokens=15,
        )
        assert allowed.allowed is False
        assert allowed.reason_code == "budget_exceeded"
        assert allowed.detail == "cost_limit_usd"

        token = str(uuid.uuid4())
        first = service.record_usage(
            run.id,
            attempt_token=token,
            provider="fake",
            model="echo",
            prompt_tokens=40,
            completion_tokens=15,
            outcome="succeeded",
        )
        assert first.run_id == run.id
        assert first.attempt_token == token
        assert first.pricing_version == "v1"
        assert first.cost_usd == Decimal("0.07")
        assert first.tokens_unknown is False
        budget = repo.get_run_budget(run.id)
        assert budget is not None
        assert budget.tokens_in_used == 40
        assert budget.tokens_out_used == 15
        assert budget.cost_used_usd == Decimal("0.07")
        assert budget.overruns == 1

        clock.advance(1)
        unknown = service.record_usage(
            run.id,
            attempt_token=token,
            provider="fake",
            model="echo",
            prompt_tokens=None,
            completion_tokens=None,
            outcome="succeeded",
        )
        assert unknown.tokens_unknown is True
        assert unknown.prompt_tokens is None and unknown.completion_tokens is None
        assert unknown.cost_usd is None
        assert unknown.pricing_version == "v1"
        after_unknown = repo.get_run_budget(run.id)
        assert after_unknown is not None
        assert after_unknown.tokens_in_used == 40
        assert after_unknown.tokens_out_used == 15
        assert after_unknown.cost_used_usd == Decimal("0.07")
        assert after_unknown.overruns == 1

        clock.advance(1)
        second = service.record_usage(
            run.id,
            attempt_token=token,
            provider="fake",
            model="echo",
            prompt_tokens=20,
            completion_tokens=10,
            outcome="succeeded",
        )
        assert second.cost_usd == Decimal("0.04")
        after_second = repo.get_run_budget(run.id)
        assert after_second is not None
        assert after_second.tokens_in_used == 60
        assert after_second.tokens_out_used == 25
        assert after_second.cost_used_usd == Decimal("0.11")
        assert after_second.overruns == 2

        calls = repo.list_model_calls(run_id=run.id)
        assert [call.id for call in calls] == [first.id, unknown.id, second.id]
        assert repo.get_model_call(unknown.id).cost_usd is None
        assert repo.get_model_call(first.id).pricing_version == "v1"

        # Pricing version change does not rewrite historical rows.
        clock.advance(1)
        later = PricingTable(
            version="v2",
            prices={
                ("fake", "echo"): ModelPrice(
                    input_per_1k_usd=Decimal("2.0"),
                    output_per_1k_usd=Decimal("4.0"),
                )
            },
        )
        third = BudgetService(repo, clock, settings, pricing=later).record_usage(
            run.id,
            attempt_token=token,
            provider="fake",
            model="echo",
            prompt_tokens=5,
            completion_tokens=5,
            outcome="succeeded",
        )
        assert third.pricing_version == "v2"
        assert third.cost_usd == Decimal("0.03")
        assert repo.get_model_call(first.id).cost_usd == Decimal("0.07")
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()
