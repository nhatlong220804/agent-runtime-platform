from __future__ import annotations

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
