from __future__ import annotations

import threading
import uuid
from dataclasses import replace
from datetime import timedelta

from agent_platform.domain.status import RunStatus
from agent_platform.service.reaper import Reaper, start_reaper_thread

BASE = dict(
    agent_name="echo",
    agent_version="0.1.0",
    input={"message": "hi"},
    timeout_seconds=30,
    max_attempts=3,
)


def create(env, **overrides):
    payload = {
        **BASE,
        "idempotency_key": f"key-{uuid.uuid4().hex[:12]}",
        **overrides,
    }
    return env.service.create_run(**payload).run


def make_reaper(env, **settings_overrides) -> Reaper:
    settings = (
        replace(env.settings, **settings_overrides) if settings_overrides else env.settings
    )
    return Reaper(env.repo, env.clock, settings, queue=env.queue)


def event_types(env, run_id):
    events, _ = env.repo.list_events(run_id, limit=100)
    return [e.type for e in events]


def test_reaper_requeues_expired_lease_with_backoff_after_grace(env):
    run = create(env)
    claimed = env.service.claim(run.id)
    assert claimed is not None
    reaper = make_reaper(env)

    env.clock.advance(40)  # lease expired at +30, grace 10: cutoff == lease_expires_at
    boundary = reaper.tick()
    assert boundary.requeued == () and boundary.recovered == ()
    assert env.repo.get_run(run.id).status == RunStatus.RUNNING

    env.clock.advance(1)  # now +41: lease_expires_at < now - grace
    report = reaper.tick()
    assert report.requeued == (run.id,)
    assert report.failed == () and report.cancelled == ()
    assert report.recovered == (run.id,)

    after = env.repo.get_run(run.id)
    assert after.status == RunStatus.QUEUED
    assert after.attempt == 1
    assert after.available_at == env.clock.now() + timedelta(seconds=1.0)
    assert after.heartbeat_at is None and after.deadline_at is None
    assert after.attempt_token is None and after.lease_owner is None
    assert after.lease_expires_at is None
    assert env.queue.enqueued == [(run.id, 1.0)]

    events, total = env.repo.list_events(run.id, limit=100)
    assert total == 5
    assert [e.type for e in events][-2:] == ["run.recovered", "run.retry_scheduled"]
    recovered, retry = events[-2], events[-1]
    assert recovered.code == "lease_expired"
    assert recovered.from_status == RunStatus.RUNNING
    assert recovered.to_status == RunStatus.QUEUED
    assert recovered.attempt == 1
    assert retry.code == "lease_expired"
    assert retry.from_status == RunStatus.RUNNING
    assert retry.to_status == RunStatus.QUEUED
    assert retry.details["next_attempt"] == 2
    assert retry.details["available_at"] == after.available_at.isoformat()

    second = reaper.tick()
    assert second.recovered == () and len(env.queue.enqueued) == 1
    events_after, total_after = env.repo.list_events(run.id, limit=100)
    assert total_after == 5 and [e.type for e in events_after].count("run.recovered") == 1


def test_reaper_backoff_grows_with_reclaimed_attempt(env):
    run = create(env, max_attempts=4)
    assert env.service.claim(run.id) is not None
    reaper = make_reaper(env)
    env.clock.advance(41)
    assert reaper.tick().requeued == (run.id,)
    env.clock.advance(1)  # available_at reached
    second = env.service.claim(run.id)
    assert second is not None and second.attempt == 2
    env.clock.advance(41)
    assert reaper.tick().requeued == (run.id,)
    assert env.queue.enqueued == [(run.id, 1.0), (run.id, 2.0)]
    after = env.repo.get_run(run.id)
    assert after.available_at == env.clock.now() + timedelta(seconds=2.0)


def test_reaper_fails_when_attempts_exhausted(env):
    run = create(env, max_attempts=1)
    assert env.service.claim(run.id) is not None
    reaper = make_reaper(env)
    env.clock.advance(41)

    report = reaper.tick()
    assert report.failed == (run.id,)
    assert report.requeued == () and report.cancelled == ()
    after = env.repo.get_run(run.id)
    assert after.status == RunStatus.FAILED
    assert after.error_code == "lease_expired"
    assert after.finished_at == env.clock.now()
    assert after.attempt_token is None and after.lease_owner is None
    assert after.lease_expires_at is None
    assert env.queue.enqueued == []

    events, total = env.repo.list_events(run.id, limit=100)
    assert total == 5
    assert [e.type for e in events][-2:] == ["run.recovered", "run.failed"]
    assert events[-2].code == "lease_expired" and events[-1].code == "lease_expired"
    assert events[-2].to_status == RunStatus.FAILED
    assert events[-1].to_status == RunStatus.FAILED
    assert reaper.tick().recovered == ()


def test_reaper_cancels_cancel_requested_run_on_expired_lease(env):
    run = create(env)
    claimed = env.service.claim(run.id)
    assert claimed is not None
    env.service.cancel_run(run.id)
    reaper = make_reaper(env)
    env.clock.advance(41)

    report = reaper.tick()
    assert report.cancelled == (run.id,)
    assert report.requeued == () and report.failed == ()
    after = env.repo.get_run(run.id)
    assert after.status == RunStatus.CANCELLED
    assert after.finished_at == env.clock.now()
    assert after.attempt_token is None and after.lease_owner is None
    assert after.lease_expires_at is None
    assert env.queue.enqueued == []

    events, total = env.repo.list_events(run.id, limit=100)
    assert total == 6  # created, queued, started, cancel_requested, recovered, cancelled
    assert [e.type for e in events][-2:] == ["run.recovered", "run.cancelled"]
    assert events[-2].to_status == RunStatus.CANCELLED
    assert events[-1].to_status == RunStatus.CANCELLED
    assert events[-1].code == "lease_expired"


def test_reaper_stale_candidates_cannot_double_recover(env, monkeypatch):
    run = create(env)
    assert env.service.claim(run.id) is not None
    env.clock.advance(41)
    cutoff = env.clock.now() - timedelta(seconds=env.settings.reaper_grace_seconds)
    stale_candidates = env.repo.list_expired_leases(cutoff)
    assert [r.id for r in stale_candidates] == [run.id]
    monkeypatch.setattr(
        env.repo, "list_expired_leases", lambda cutoff, limit=100: stale_candidates
    )
    first = make_reaper(env).tick()
    second = make_reaper(env).tick()
    assert first.requeued == (run.id,)
    assert second.recovered == ()
    _, total = env.repo.list_events(run.id, limit=100)
    assert total == 5
    assert env.queue.enqueued == [(run.id, 1.0)]


def test_reaper_does_not_override_completed_run(env, monkeypatch):
    run = create(env)
    claimed = env.service.claim(run.id)
    assert claimed is not None
    env.clock.advance(41)
    cutoff = env.clock.now() - timedelta(seconds=env.settings.reaper_grace_seconds)
    stale_candidates = env.repo.list_expired_leases(cutoff)
    assert env.service.complete_success(claimed, {"ok": True}) is True
    monkeypatch.setattr(
        env.repo, "list_expired_leases", lambda cutoff, limit=100: stale_candidates
    )
    report = make_reaper(env).tick()
    assert report.recovered == ()
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED and final.attempt == 1
    assert event_types(env, run.id) == [
        "run.created",
        "run.queued",
        "run.started",
        "run.succeeded",
    ]
    assert env.queue.enqueued == []


def test_reaper_skips_run_after_late_heartbeat(env, monkeypatch):
    run = create(env)
    claimed = env.service.claim(run.id)
    assert claimed is not None
    env.clock.advance(41)
    cutoff = env.clock.now() - timedelta(seconds=env.settings.reaper_grace_seconds)
    stale_candidates = env.repo.list_expired_leases(cutoff)
    assert env.service.heartbeat(claimed) is True  # renews lease before reaper update
    renewed_lease = env.repo.get_run(run.id).lease_expires_at
    monkeypatch.setattr(
        env.repo, "list_expired_leases", lambda cutoff, limit=100: stale_candidates
    )
    report = make_reaper(env).tick()
    assert report.recovered == ()
    after = env.repo.get_run(run.id)
    assert after.status == RunStatus.RUNNING
    assert after.heartbeat_at == env.clock.now()
    assert after.lease_expires_at == renewed_lease
    assert after.attempt_token == claimed.attempt_token
    assert event_types(env, run.id) == ["run.created", "run.queued", "run.started"]
    assert env.queue.enqueued == []


def test_reaper_ignores_running_run_without_lease(env):
    run = create(env)
    env.repo.guarded_update(
        run.id,
        expected_row_version=run.row_version,
        expected_status=RunStatus.QUEUED,
        changes={
            "status": RunStatus.RUNNING,
            "attempt": 1,
            "attempt_token": str(uuid.uuid4()),
            "lease_owner": "legacy",
            "lease_expires_at": None,
            "heartbeat_at": env.clock.now(),
        },
        events=[],
        now=env.clock.now(),
    )
    env.clock.advance(1000)
    assert make_reaper(env).tick().recovered == ()
    assert env.repo.get_run(run.id).status == RunStatus.RUNNING


class _FakeStop:
    def __init__(self, remaining_waits: int) -> None:
        self.remaining = remaining_waits
        self.waits: list[float] = []

    def is_set(self) -> bool:
        return self.remaining <= 0

    def wait(self, timeout: float) -> bool:
        self.waits.append(timeout)
        self.remaining -= 1
        return False


class _StubReaper(Reaper):
    def __init__(self, tick_fn, tick_seconds: float = 1.0) -> None:
        self._tick_fn = tick_fn
        self.tick_seconds = tick_seconds
        self.tick_calls = 0

    def tick(self):
        self.tick_calls += 1
        return self._tick_fn(self.tick_calls)


def test_reaper_run_forever_ticks_until_stop_and_logs_failures(caplog):
    attempts: list[int] = []

    def tick(n):
        attempts.append(n)
        if n == 1:
            raise RuntimeError("database unavailable (test)")
        return None

    reaper = _StubReaper(tick, tick_seconds=0.5)
    stop = _FakeStop(remaining_waits=2)
    with caplog.at_level("ERROR", logger="agent_platform.reaper"):
        reaper.run_forever(stop)  # type: ignore[arg-type]
    assert attempts == [1, 2]
    assert stop.waits == [0.5, 0.5]
    assert any("reaper tick failed" in record.message for record in caplog.records)


def test_start_reaper_thread_runs_as_daemon():
    done = threading.Event()

    class FakeReaper:
        def run_forever(self) -> None:
            done.set()

    thread = start_reaper_thread(FakeReaper())  # type: ignore[arg-type]
    assert thread.daemon is True
    assert done.wait(timeout=2.0)
    thread.join(timeout=2.0)
    assert not thread.is_alive()
