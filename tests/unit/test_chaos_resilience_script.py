from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_module():
    spec = importlib.util.spec_from_file_location(
        "chaos_resilience_script", ROOT / "scripts" / "chaos_resilience.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


chaos = load_module()


def _event(event_type, attempt, *, code=None):
    return {"type": event_type, "attempt": attempt, "code": code}


POISON_EVENTS = [
    _event("run.created", 0),
    _event("run.queued", 0),
    _event("run.started", 1),
    _event("run.recovered", 1, code="lease_expired"),
    _event("run.retry_scheduled", 1, code="lease_expired"),
    _event("run.started", 2),
    _event("run.recovered", 2, code="lease_expired"),
    _event("run.failed", 2, code="lease_expired"),
]


def test_parse_iso_ms_and_reconcile_log_records():
    epoch = chaos.parse_iso_ms("2026-01-01T00:00:00Z")
    assert chaos.parse_iso_ms("2026-01-01T00:00:00.250Z") - epoch == 250.0

    good = json.dumps(
        {
            "ts": "2026-01-01T00:00:01Z",
            "component": "reconciler",
            "event": "reconciler_requeued_lost_run",
            "run_id": "run-1",
            "msg": "reconciler_requeued_lost_run run_id=run-1",
        }
    )
    unrelated = json.dumps({"event": "worker_flag", "run_id": "run-2"})
    other_event = json.dumps(
        {"event": "reconciler_tick_failed", "run_id": "run-3"}
    )
    text = "\n".join(
        [
            "plain non-json line",
            good,
            "{\"event\": \"reconciler_requeued_lost_run\", broken",
            unrelated,
            other_event,
        ]
    )
    records = chaos.reconcile_log_records(text)
    assert records == [
        {
            "ts": "2026-01-01T00:00:01Z",
            "component": "reconciler",
            "event": "reconciler_requeued_lost_run",
            "run_id": "run-1",
            "msg": "reconciler_requeued_lost_run run_id=run-1",
        }
    ]


def test_redis_restart_recovery_accepts_lossy_reconciled_and_aof_preserved_only():
    base = dict(
        jobs_lost=False,
        jobs_preserved=False,
        reconciled_all=False,
        runs_succeeded_once=True,
        reconcile_records=0,
    )
    # Lossy Redis: jobs lost, reconciler must log every run.
    assert chaos.redis_restart_recovery_valid(
        **{**base, "jobs_lost": True, "reconciled_all": True, "reconcile_records": 4}
    )
    assert not chaos.redis_restart_recovery_valid(**{**base, "jobs_lost": True})
    # AOF Redis: jobs preserved, no reconciliation needed and none should occur.
    assert chaos.redis_restart_recovery_valid(
        **{**base, "jobs_preserved": True, "reconcile_records": 0}
    )
    assert not chaos.redis_restart_recovery_valid(
        **{**base, "jobs_preserved": True, "reconcile_records": 1}
    )
    assert not chaos.redis_restart_recovery_valid(**base)
    assert not chaos.redis_restart_recovery_valid(
        **{
            **base,
            "jobs_preserved": True,
            "runs_succeeded_once": False,
        }
    )


def test_poison_checks_accept_bounded_attempts_and_reject_extra_attempt():
    good = chaos.poison_checks(
        POISON_EVENTS,
        final_status="failed",
        final_attempt=2,
        final_error_code="lease_expired",
        max_attempts=2,
    )
    assert good["ok"] is True
    assert good["started_attempts"] == [1, 2]
    assert good["recovered_attempts"] == [1, 2]
    assert good["terminal_events"] == [
        {"type": "run.failed", "attempt": 2, "code": "lease_expired"}
    ]

    extra_attempt = chaos.poison_checks(
        POISON_EVENTS
        + [_event("run.started", 3), _event("run.succeeded", 3)],
        final_status="failed",
        final_attempt=2,
        final_error_code="lease_expired",
        max_attempts=2,
    )
    assert extra_attempt["ok"] is False
    assert extra_attempt["checks"]["no_attempt_beyond_limit"] is False
    assert extra_attempt["checks"]["single_terminal_failed_event"] is False

    false_success = chaos.poison_checks(
        [e for e in POISON_EVENTS if e["type"] != "run.failed"]
        + [_event("run.succeeded", 2)],
        final_status="succeeded",
        final_attempt=2,
        final_error_code=None,
        max_attempts=2,
    )
    assert false_success["ok"] is False
    assert false_success["checks"]["final_failed_lease_expired"] is False


def test_scheduler_run_verdict_accepts_one_cron_run_and_rejects_duplicates():
    schedule_id = "sched-1"
    run = {
        "status": "succeeded",
        "attempt": 1,
        "trigger_type": "cron",
        "schedule_id": schedule_id,
        "trigger_key": "abc123",
    }
    events = [
        _event("run.created", 0),
        _event("run.queued", 0),
        _event("run.started", 1),
        _event("run.succeeded", 1),
    ]
    good = chaos.scheduler_run_verdict([run], events, schedule_id=schedule_id)
    assert good["ok"] is True
    assert all(good["checks"].values())

    two_runs = chaos.scheduler_run_verdict(
        [run, dict(run)], events, schedule_id=schedule_id
    )
    assert two_runs["ok"] is False
    assert two_runs["checks"]["one_run_for_schedule"] is False

    wrong_trigger = chaos.scheduler_run_verdict(
        [{**run, "trigger_type": "api"}], events, schedule_id=schedule_id
    )
    assert wrong_trigger["checks"]["cron_trigger_fields"] is False

    missing_key = chaos.scheduler_run_verdict(
        [{**run, "trigger_key": None}], events, schedule_id=schedule_id
    )
    assert missing_key["checks"]["cron_trigger_fields"] is False
