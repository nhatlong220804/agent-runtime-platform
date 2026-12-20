from __future__ import annotations

import uuid
from datetime import timedelta

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.models import TAXONOMY_EVENTS
from agent_platform.domain.status import RunStatus
from agent_platform.service.reaper import Reaper
from agent_platform.service.runs import RunService

TERMINAL_EVENT_TYPES = {
    "run.succeeded",
    "run.failed",
    "run.timed_out",
    "run.cancelled",
}


def make() -> tuple[RunService, InMemoryRepository, FakeClock, Settings]:
    clock = FakeClock()
    repo = InMemoryRepository()
    settings = Settings()
    return RunService(repo, clock, settings), repo, clock, settings


def create(svc: RunService, **overrides):
    payload = {
        "agent_name": "echo",
        "agent_version": "0.1.0",
        "input": {"message": "hi"},
        "idempotency_key": f"key-{uuid.uuid4().hex[:12]}",
        "timeout_seconds": 30,
        "max_attempts": 3,
    }
    payload.update(overrides)
    return svc.create_run(**payload).run


def event_types(repo: InMemoryRepository, run_id: str) -> list[str]:
    events, _ = repo.list_events(run_id, limit=100)
    return [event.type for event in events]


def assert_taxonomy(repo: InMemoryRepository, run_id: str, expected: list[str]) -> None:
    events, total = repo.list_events(run_id, limit=100)
    types = [event.type for event in events]
    assert total == len(events) and len(expected) == len(events)
    assert types == expected
    assert [event.seq for event in events] == list(range(1, total + 1))
    assert set(types) <= TAXONOMY_EVENTS
    assert all(event.run_id == run_id for event in events)
    assert all(event.code is None or len(event.code) <= 64 for event in events)
    assert types[0] == "run.created" and types[1] == "run.queued"
    assert sum(1 for t in types if t in TERMINAL_EVENT_TYPES) <= 1


def test_scripted_transitions_emit_expected_event_type_sequences():
    # success
    svc, repo, _, _ = make()
    run = create(svc)
    claimed = svc.claim(run.id)
    assert claimed is not None
    assert svc.complete_success(claimed, {"ok": True}) is True
    assert_taxonomy(
        repo, run.id, ["run.created", "run.queued", "run.started", "run.succeeded"]
    )

    # retry scheduled then success
    svc, repo, clock, _ = make()
    run = create(svc)
    claimed = svc.claim(run.id)
    assert claimed is not None
    available_at = claimed.started_at + timedelta(seconds=1)
    assert svc.schedule_retry(claimed, available_at=available_at) is True
    clock.advance(1)
    second = svc.claim(run.id)
    assert second is not None
    assert svc.complete_success(second, {"ok": True}) is True
    assert_taxonomy(
        repo,
        run.id,
        [
            "run.created",
            "run.queued",
            "run.started",
            "run.retry_scheduled",
            "run.started",
            "run.succeeded",
        ],
    )

    # permanent failure
    svc, repo, _, _ = make()
    run = create(svc)
    claimed = svc.claim(run.id)
    assert claimed is not None
    assert svc.complete_failure(claimed, "runner_permanent", "boom") is True
    assert_taxonomy(
        repo, run.id, ["run.created", "run.queued", "run.started", "run.failed"]
    )

    # timeout
    svc, repo, _, _ = make()
    run = create(svc)
    claimed = svc.claim(run.id)
    assert claimed is not None
    assert svc.complete_timeout(claimed) is True
    assert_taxonomy(
        repo, run.id, ["run.created", "run.queued", "run.started", "run.timed_out"]
    )

    # cancel while queued
    svc, repo, _, _ = make()
    run = create(svc)
    assert svc.cancel_run(run.id).status == RunStatus.CANCELLED
    assert_taxonomy(repo, run.id, ["run.created", "run.queued", "run.cancelled"])

    # cooperative cancel while running
    svc, repo, _, _ = make()
    run = create(svc)
    claimed = svc.claim(run.id)
    assert claimed is not None
    svc.cancel_run(run.id)
    assert svc.finish_cancelled(claimed) is True
    assert_taxonomy(
        repo,
        run.id,
        [
            "run.created",
            "run.queued",
            "run.started",
            "run.cancel_requested",
            "run.cancelled",
        ],
    )

    # lease-expiry recovery branch then success on the next attempt
    svc, repo, clock, settings = make()
    run = create(svc)
    claimed = svc.claim(run.id)
    assert claimed is not None
    clock.advance(41)
    report = Reaper(repo, clock, settings).tick()
    assert report.requeued == (run.id,)
    clock.advance(1)
    second = svc.claim(run.id)
    assert second is not None
    assert svc.complete_success(second, {"ok": True}) is True
    assert_taxonomy(
        repo,
        run.id,
        [
            "run.created",
            "run.queued",
            "run.started",
            "run.recovered",
            "run.retry_scheduled",
            "run.started",
            "run.succeeded",
        ],
    )
    assert event_types(repo, run.id)[-1] == "run.succeeded"


def test_run_heartbeat_is_in_taxonomy_but_does_not_append_events():
    svc, repo, clock, _ = make()
    run = create(svc)
    claimed = svc.claim(run.id)
    assert claimed is not None
    clock.advance(5)
    assert svc.heartbeat(claimed) is True
    assert "run.heartbeat" in TAXONOMY_EVENTS
    assert_taxonomy(repo, run.id, ["run.created", "run.queued", "run.started"])
