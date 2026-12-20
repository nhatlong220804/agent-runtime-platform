from __future__ import annotations

import threading
import time
import uuid
from dataclasses import replace

from agent_platform.domain.errors import QueueUnavailable
from agent_platform.domain.status import RunStatus
from agent_platform.service.reconciler import Reconciler, start_reconciler_thread


class ReconcileQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, float]] = []
        self.live: set[str] = set()
        self.lookup_error: Exception | None = None
        self.enqueue_error: Exception | None = None

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        if self.enqueue_error is not None:
            raise self.enqueue_error
        self.enqueued.append((run_id, delay_seconds))

    def pending_run_ids(self) -> set[str]:
        if self.lookup_error is not None:
            raise self.lookup_error
        return set(self.live)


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


def test_reconciler_requeues_only_old_queued_runs_without_live_job(env):
    old_lost = create(env)
    old_live = create(env)
    env.clock.advance(40)
    young = create(env)  # available_at == now, newer than the 30 s cutoff
    queue = ReconcileQueue()
    queue.live = {old_live.id}
    settings = replace(env.settings, reconcile_age_seconds=30.0)
    reconciler = Reconciler(env.repo, queue, env.clock, settings)

    report = reconciler.tick()

    assert report.scanned == 2
    assert report.known_live == 1
    assert report.requeued == (old_lost.id,)
    assert queue.enqueued == [(old_lost.id, 0.0)]
    assert env.repo.get_run(old_lost.id).status == RunStatus.QUEUED
    assert env.repo.get_run(old_live.id).status == RunStatus.QUEUED
    assert env.repo.get_run(young.id).status == RunStatus.QUEUED

    # Second tick: still queued but still missing in queue (e.g. Redis down again) -> safe retry.
    queue.enqueued.clear()
    queue.live = {old_live.id}
    second = reconciler.tick()
    assert second.requeued == (old_lost.id,)
    assert queue.enqueued == [(old_lost.id, 0.0)]


def test_reconciler_skips_when_pending_lookup_fails_and_keeps_run_queued(env):
    old = create(env)
    env.clock.advance(40)
    queue = ReconcileQueue()
    queue.lookup_error = QueueUnavailable("queue unavailable: redis down")
    reconciler = Reconciler(
        env.repo, queue, env.clock, replace(env.settings, reconcile_age_seconds=30.0)
    )

    report = reconciler.tick()

    assert report.scanned == 1
    assert report.requeued == ()
    assert queue.enqueued == []
    assert env.repo.get_run(old.id).status == RunStatus.QUEUED

    queue.lookup_error = None
    queue.enqueue_error = QueueUnavailable("queue unavailable: enqueue failed")
    second = reconciler.tick()
    assert second.requeued == ()
    assert env.repo.get_run(old.id).status == RunStatus.QUEUED

    queue.enqueue_error = None
    third = reconciler.tick()
    assert third.requeued == (old.id,)
    assert queue.enqueued == [(old.id, 0.0)]


def test_reconciler_run_forever_ticks_until_stop(env):
    queue = ReconcileQueue()
    reconciler = Reconciler(
        env.repo,
        queue,
        env.clock,
        replace(
            env.settings,
            reconcile_age_seconds=0.0,
            reconcile_tick_seconds=0.01,
        ),
    )
    old = create(env)
    env.clock.advance(1)
    stop = threading.Event()

    thread = threading.Thread(target=reconciler.run_forever, args=(stop,), daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not queue.enqueued:
            time.sleep(0.01)
        assert (old.id, 0.0) in queue.enqueued
    finally:
        stop.set()
        thread.join(timeout=2.0)
    assert not thread.is_alive()


def test_start_reconciler_thread_returns_daemon():
    class FakeReconciler:
        def run_forever(self) -> None:
            return None

    thread = start_reconciler_thread(FakeReconciler())  # type: ignore[arg-type]
    assert thread.daemon is True
    thread.join(timeout=2.0)
    assert not thread.is_alive()
