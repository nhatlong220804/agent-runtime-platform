from __future__ import annotations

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
