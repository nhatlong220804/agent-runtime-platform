from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "chaos_worker.py"


def load_module():
    spec = importlib.util.spec_from_file_location("chaos_worker_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


chaos = load_module()


def _event(event_type, attempt, created_at, seq, code=None):
    return {
        "seq": seq,
        "type": event_type,
        "attempt": attempt,
        "code": code,
        "created_at": created_at,
    }


SAMPLE_EVENTS = [
    _event("run.created", 0, "2026-01-01T00:00:00Z", 1),
    _event("run.queued", 0, "2026-01-01T00:00:00Z", 2),
    _event("run.started", 1, "2026-01-01T00:00:01Z", 3),
    _event("run.recovered", 1, "2026-01-01T00:00:40Z", 4, code="lease_expired"),
    _event("run.retry_scheduled", 1, "2026-01-01T00:00:40Z", 5, code="lease_expired"),
    _event("run.started", 2, "2026-01-01T00:00:42Z", 6),
    _event("run.succeeded", 2, "2026-01-01T00:00:52Z", 7),
]


def test_parse_iso_ms_and_recovery_seconds():
    epoch = chaos.parse_iso_ms("2026-01-01T00:00:00Z")
    assert chaos.recovery_seconds(epoch, SAMPLE_EVENTS) == 40.0
    assert chaos.parse_iso_ms("2026-01-01T00:00:00.250Z") - epoch == 250.0
    import pytest

    with pytest.raises(ValueError):
        chaos.recovery_seconds(epoch, SAMPLE_EVENTS[:3])


def test_zombie_immunity_check_accepts_recovered_single_terminal_attempt():
    result = chaos.zombie_immunity_check(
        SAMPLE_EVENTS, final_status="succeeded", final_attempt=2
    )
    assert result["ok"] is True
    assert result["started_attempts"] == [1, 2]
    assert result["terminal_events"] == [{"type": "run.succeeded", "attempt": 2}]


def test_zombie_immunity_check_rejects_duplicate_or_stale_terminal():
    duplicate = SAMPLE_EVENTS + [
        _event("run.failed", 2, "2026-01-01T00:00:53Z", 8, code="late")
    ]
    result = chaos.zombie_immunity_check(
        duplicate, final_status="succeeded", final_attempt=2
    )
    assert result["ok"] is False
    assert result["checks"]["single_terminal_event"] is False

    stale_terminal = SAMPLE_EVENTS[:-1] + [
        _event("run.succeeded", 1, "2026-01-01T00:00:52Z", 7)
    ]
    result2 = chaos.zombie_immunity_check(
        stale_terminal, final_status="succeeded", final_attempt=2
    )
    assert result2["ok"] is False
    assert result2["checks"]["no_terminal_for_stale_attempt"] is False
