"""M4-T12 integration tests: model gateway, budget outcomes and budget API on PostgreSQL."""

from __future__ import annotations

import os
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.api.app import create_app
from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.model.gateway import FakeModelProvider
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


class _FakeQueue:
    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        pass

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        pass

    def ping(self) -> bool:
        return True


def test_model_gateway_budget_api_and_accounting_on_postgres():
    cfg = _config()
    command.upgrade(cfg, "head")
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        repo = SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))
        clock = FakeClock()
        settings = Settings(
            model_tokens_in_limit=200,
            model_tokens_out_limit=50,
            model_cost_limit_usd=Decimal("1.0"),
        )
        provider = FakeModelProvider()
        pricing = PricingTable(
            version="v1",
            prices={
                ("fake", "echo"): ModelPrice(
                    input_per_1k_usd=Decimal("1.0"),
                    output_per_1k_usd=Decimal("2.0"),
                )
            },
        )
        app = create_app(
            settings=settings,
            repository=repo,
            queue=_FakeQueue(),
            clock=clock,
            model_provider=provider,
            model_pricing=pricing,
        )
        client = TestClient(app)
        run = RunService(repo, clock, settings).create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "pg model gateway"},
            idempotency_key=f"pg-mg-{uuid.uuid4().hex[:10]}",
            timeout_seconds=30,
            max_attempts=3,
        ).run
        gateway = app.state.model_gateway

        initial = client.get(f"/runs/{run.id}/budget")
        assert initial.status_code == 200, initial.text
        assert initial.json()["tokens_in_limit"] == 200
        assert initial.json()["tokens_out_limit"] == 50
        assert initial.json()["cost_limit_usd"] == "1.000000"
        assert initial.json()["overruns"] == 0

        provider.set_response(
            "fake", "echo", text="ok", prompt_tokens=60, completion_tokens=20
        )
        token = str(uuid.uuid4())
        first = gateway.generate(
            run_id=run.id,
            attempt_token=token,
            provider="fake",
            model="echo",
            prompt="hi",
            max_output_tokens=20,
        )
        assert first.outcome == "succeeded" and first.text == "ok"
        assert first.cost_usd == Decimal("0.1")
        stored = repo.get_model_call(first.model_call_id)
        assert stored is not None
        assert stored.cost_usd == Decimal("0.1")
        assert stored.pricing_version == "v1"
        assert stored.outcome == "succeeded"
        after_first = client.get(f"/runs/{run.id}/budget").json()
        assert after_first["tokens_in_used"] == 60
        assert after_first["tokens_out_used"] == 20
        assert after_first["cost_used_usd"] == "0.100000"
        assert after_first["tokens_in_remaining"] == 140
        assert after_first["tokens_out_remaining"] == 30
        assert after_first["cost_remaining_usd"] == "0.900000"
        assert after_first["overruns"] == 0
        assert after_first["tokens_in_exceeded"] is False

        clock.advance(1)
        provider.set_response(
            "fake", "echo", text="unmetered", prompt_tokens=None, completion_tokens=None
        )
        third = gateway.generate(
            run_id=run.id,
            attempt_token=token,
            provider="fake",
            model="echo",
            prompt="hi",
        )
        assert third.outcome == "tokens_unknown"
        assert third.text == "unmetered"
        assert third.cost_usd is None and third.tokens_unknown is True
        stored_third = repo.get_model_call(third.model_call_id)
        assert stored_third is not None
        assert stored_third.tokens_unknown is True
        assert stored_third.cost_usd is None
        assert stored_third.outcome == "tokens_unknown"
        after_third = client.get(f"/runs/{run.id}/budget").json()
        assert after_third == after_first

        clock.advance(1)
        provider.set_response(
            "fake", "echo", text="over", prompt_tokens=80, completion_tokens=60
        )
        second = gateway.generate(
            run_id=run.id,
            attempt_token=token,
            provider="fake",
            model="echo",
            prompt="hi",
            max_output_tokens=20,
        )
        assert second.outcome == "budget_exceeded"
        assert second.overrun is True and second.called is True
        assert second.text is None
        assert second.detail == "tokens_out_limit"
        assert second.cost_usd == Decimal("0.2")
        stored_second = repo.get_model_call(second.model_call_id)
        assert stored_second is not None
        assert stored_second.outcome == "budget_exceeded"
        assert stored_second.cost_usd == Decimal("0.2")
        after_second = client.get(f"/runs/{run.id}/budget").json()
        assert after_second["tokens_in_used"] == 140
        assert after_second["tokens_out_used"] == 80
        assert after_second["cost_used_usd"] == "0.300000"
        assert after_second["tokens_in_exceeded"] is False
        assert after_second["tokens_out_exceeded"] is True
        assert after_second["overruns"] == 1
        assert after_second["tokens_out_remaining"] == 0

        clock.advance(1)
        calls_before_refusal = len(provider.calls)
        fourth = gateway.generate(
            run_id=run.id,
            attempt_token=token,
            provider="fake",
            model="echo",
            prompt="hi",
        )
        assert fourth.outcome == "budget_exceeded"
        assert fourth.called is False and fourth.overrun is False
        assert fourth.detail == "tokens_out_limit"
        assert len(provider.calls) == calls_before_refusal
        calls = repo.list_model_calls(run_id=run.id)
        assert [call.outcome for call in calls] == [
            "succeeded",
            "tokens_unknown",
            "budget_exceeded",
            "budget_exceeded",
        ]
        assert repo.get_run_budget(run.id).overruns == 1

        missing = client.get(f"/runs/{uuid.uuid4()}/budget")
        assert missing.status_code == 404
        assert missing.json()["error"]["code"] == "run_not_found"
    finally:
        try:
            _truncate(engine)
        finally:
            engine.dispose()
