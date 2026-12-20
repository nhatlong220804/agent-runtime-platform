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
