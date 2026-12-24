from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agent_platform.service.queue import ceil_schedule_time, rq_worker_class


def test_ceil_schedule_time_never_schedules_before_target():
    cases = [
        datetime(2026, 1, 1, 0, 0, 0, 123456, tzinfo=UTC),
        datetime(2026, 1, 1, 0, 0, 0, 600000, tzinfo=UTC),
        datetime(2026, 1, 1, 0, 0, 0, 999999, tzinfo=UTC),
        datetime(2026, 1, 1, 0, 0, 0, 0, tzinfo=UTC),
    ]
    for now in cases:
        for delay in (0.5, 1.5, 2.0, 60.0):
            target = now + timedelta(seconds=delay)
            scheduled = ceil_schedule_time(now, delay)
            assert scheduled.microsecond == 0
            # RQ stores scheduled jobs as integer epoch seconds (floor); the stored
            # score must still be >= target so the job is never due before available_at.
            floor_score = scheduled.replace(microsecond=0)
            assert floor_score >= target
            assert scheduled - floor_score == timedelta(0)
            assert scheduled - target < timedelta(seconds=1)


def test_ceil_schedule_time_keeps_exact_whole_second():
    now = datetime(2026, 1, 1, 0, 0, 0, 0, tzinfo=UTC)
    assert ceil_schedule_time(now, 2.0) == datetime(2026, 1, 1, 0, 0, 2, 0, tzinfo=UTC)


def test_rq_worker_class_uses_simple_worker_on_windows_or_when_configured():
    from rq import SimpleWorker, Worker

    assert rq_worker_class("nt") is SimpleWorker
    assert rq_worker_class("posix") is Worker
    assert rq_worker_class("posix", simple_worker=True) is SimpleWorker
    assert rq_worker_class("nt", simple_worker=False) is SimpleWorker


def test_enqueue_diff_sets_long_job_timeout():
    from agent_platform.service.queue import DIFF_JOB_TIMEOUT_SECONDS, RQQueue

    class FakeDiffQueue:
        def __init__(self) -> None:
            self.calls = []

        def enqueue(self, *args, **kwargs):
            self.calls.append((args, kwargs))

    queue = RQQueue("redis://unused")
    fake = FakeDiffQueue()
    queue._diff_queue = fake
    queue._connection = object()
    queue.enqueue_diff("diff-1")
    assert fake.calls == [
        (
            ("agent_platform.diff.worker.process_diff_job", "diff-1"),
            {"job_timeout": DIFF_JOB_TIMEOUT_SECONDS},
        )
    ]
    assert DIFF_JOB_TIMEOUT_SECONDS >= 7300
