from __future__ import annotations

from decimal import Decimal

import pytest

from agent_platform.config import Settings


def test_settings_scheduler_defaults_and_env_parsing(monkeypatch):
    monkeypatch.delenv("SCHEDULER_ENABLED", raising=False)
    monkeypatch.delenv("SCHEDULER_TICK_SECONDS", raising=False)
    defaults = Settings.from_env()
    assert defaults.scheduler_enabled is False
    assert defaults.scheduler_tick_seconds == 1.0

    monkeypatch.setenv("SCHEDULER_ENABLED", "true")
    monkeypatch.setenv("SCHEDULER_TICK_SECONDS", "0.25")
    enabled = Settings.from_env()
    assert enabled.scheduler_enabled is True
    assert enabled.scheduler_tick_seconds == 0.25

    monkeypatch.setenv("SCHEDULER_ENABLED", "0")
    assert Settings.from_env().scheduler_enabled is False


def test_settings_approval_ttl_defaults_and_env_parsing(monkeypatch):
    monkeypatch.delenv("APPROVAL_TTL_SECONDS", raising=False)
    assert Settings.from_env().approval_ttl_seconds == 86_400

    monkeypatch.setenv("APPROVAL_TTL_SECONDS", "120")
    assert Settings.from_env().approval_ttl_seconds == 120


def test_settings_model_budget_defaults_and_env_parsing(monkeypatch):
    for name in (
        "MODEL_TOKENS_IN_LIMIT",
        "MODEL_TOKENS_OUT_LIMIT",
        "MODEL_COST_LIMIT_USD",
        "MODEL_PRICING_JSON",
        "MODEL_PROVIDER_URL",
        "MODEL_PROVIDER_API_KEY",
        "MODEL_PROVIDER_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings.from_env()
    assert defaults.model_tokens_in_limit == 8000
    assert defaults.model_tokens_out_limit == 4000
    assert defaults.model_cost_limit_usd == Decimal("0")
    assert defaults.model_pricing_json == ""
    assert defaults.model_provider_url == ""
    assert defaults.model_provider_api_key == ""
    assert defaults.model_provider_timeout_seconds == 30.0

    monkeypatch.setenv("MODEL_TOKENS_IN_LIMIT", "1234")
    monkeypatch.setenv("MODEL_TOKENS_OUT_LIMIT", "456")
    monkeypatch.setenv("MODEL_COST_LIMIT_USD", "0.25")
    monkeypatch.setenv("MODEL_PRICING_JSON", '{"version": "v1"}')
    monkeypatch.setenv("MODEL_PROVIDER_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.setenv("MODEL_PROVIDER_API_KEY", "env-only-key")
    monkeypatch.setenv("MODEL_PROVIDER_TIMEOUT_SECONDS", "7.5")
    overridden = Settings.from_env()
    assert overridden.model_tokens_in_limit == 1234
    assert overridden.model_tokens_out_limit == 456
    assert overridden.model_cost_limit_usd == Decimal("0.25")
    assert overridden.model_pricing_json == '{"version": "v1"}'
    assert overridden.model_provider_url == "http://127.0.0.1:9999/v1"
    assert overridden.model_provider_api_key == "env-only-key"
    assert overridden.model_provider_timeout_seconds == 7.5

    monkeypatch.setenv("MODEL_COST_LIMIT_USD", "not-a-number")
    with pytest.raises(ValueError):
        Settings.from_env()


def test_settings_webhook_secrets_env_parsing(monkeypatch):
    monkeypatch.delenv("WEBHOOK_SECRETS", raising=False)
    assert Settings.from_env().webhook_secrets == {}

    monkeypatch.setenv("WEBHOOK_SECRETS", '{"github": "s1", "stripe": "s2"}')
    assert Settings.from_env().webhook_secrets == {"github": "s1", "stripe": "s2"}

    for raw in ("not-json", '["github"]', '{"github": ""}', '{"github": 123}'):
        monkeypatch.setenv("WEBHOOK_SECRETS", raw)
        with pytest.raises(ValueError):
            Settings.from_env()


def test_settings_sse_defaults_and_env_parsing(monkeypatch):
    monkeypatch.delenv("SSE_POLL_MS", raising=False)
    monkeypatch.delenv("SSE_HEARTBEAT_SECONDS", raising=False)
    defaults = Settings.from_env()
    assert defaults.sse_poll_ms == 300
    assert defaults.sse_heartbeat_seconds == 15.0

    monkeypatch.setenv("SSE_POLL_MS", "50")
    monkeypatch.setenv("SSE_HEARTBEAT_SECONDS", "1.5")
    overridden = Settings.from_env()
    assert overridden.sse_poll_ms == 50
    assert overridden.sse_heartbeat_seconds == 1.5


def test_settings_heartbeat_and_lease_defaults_and_env_parsing(monkeypatch):
    monkeypatch.delenv("HEARTBEAT_SECONDS", raising=False)
    monkeypatch.delenv("LEASE_TTL_SECONDS", raising=False)
    defaults = Settings.from_env()
    assert defaults.heartbeat_seconds == 5.0
    assert defaults.lease_ttl_seconds == 30.0

    monkeypatch.setenv("HEARTBEAT_SECONDS", "2.5")
    monkeypatch.setenv("LEASE_TTL_SECONDS", "15")
    overridden = Settings.from_env()
    assert overridden.heartbeat_seconds == 2.5
    assert overridden.lease_ttl_seconds == 15.0


def test_settings_reaper_defaults_and_env_parsing(monkeypatch):
    for name in ("REAPER_ENABLED", "REAPER_TICK_SECONDS", "REAPER_GRACE_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings.from_env()
    assert defaults.reaper_enabled is False
    assert defaults.reaper_tick_seconds == 1.0
    assert defaults.reaper_grace_seconds == 10.0

    monkeypatch.setenv("REAPER_ENABLED", "true")
    monkeypatch.setenv("REAPER_TICK_SECONDS", "0.5")
    monkeypatch.setenv("REAPER_GRACE_SECONDS", "2.5")
    overridden = Settings.from_env()
    assert overridden.reaper_enabled is True
    assert overridden.reaper_tick_seconds == 0.5
    assert overridden.reaper_grace_seconds == 2.5


def test_settings_otel_defaults_and_env_parsing(monkeypatch):
    monkeypatch.delenv("OTEL_ENABLED", raising=False)
    assert Settings.from_env().otel_enabled is False
    monkeypatch.setenv("OTEL_ENABLED", "true")
    assert Settings.from_env().otel_enabled is True


def test_settings_log_json_defaults_and_env_parsing(monkeypatch):
    monkeypatch.delenv("LOG_JSON", raising=False)
    assert Settings.from_env().log_json is False
    monkeypatch.setenv("LOG_JSON", "true")
    assert Settings.from_env().log_json is True


def test_settings_reconcile_defaults_and_env_parsing(monkeypatch):
    for name in ("RECONCILE_ENABLED", "RECONCILE_TICK_SECONDS", "RECONCILE_AGE_SECONDS"):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings.from_env()
    assert defaults.reconcile_enabled is False
    assert defaults.reconcile_tick_seconds == 5.0
    assert defaults.reconcile_age_seconds == 30.0

    monkeypatch.setenv("RECONCILE_ENABLED", "true")
    monkeypatch.setenv("RECONCILE_TICK_SECONDS", "2")
    monkeypatch.setenv("RECONCILE_AGE_SECONDS", "12.5")
    overridden = Settings.from_env()
    assert overridden.reconcile_enabled is True
    assert overridden.reconcile_tick_seconds == 2.0
    assert overridden.reconcile_age_seconds == 12.5


def test_settings_diff_worker_defaults_and_env_parsing(monkeypatch):
    for name in (
        "DIFF_WORKER_ENABLED",
        "DIFF_POLL_INTERVAL_SECONDS",
        "DIFF_DEFAULT_WAIT_TIMEOUT_SECONDS",
    ):
        monkeypatch.delenv(name, raising=False)
    defaults = Settings.from_env()
    assert defaults.diff_worker_enabled is False
    assert defaults.diff_poll_interval_seconds == 0.25
    assert defaults.diff_default_wait_timeout_seconds == 600

    monkeypatch.setenv("DIFF_WORKER_ENABLED", "true")
    monkeypatch.setenv("DIFF_POLL_INTERVAL_SECONDS", "0.5")
    monkeypatch.setenv("DIFF_DEFAULT_WAIT_TIMEOUT_SECONDS", "1200")
    overridden = Settings.from_env()
    assert overridden.diff_worker_enabled is True
    assert overridden.diff_poll_interval_seconds == 0.5
    assert overridden.diff_default_wait_timeout_seconds == 1200
