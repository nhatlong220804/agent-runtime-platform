from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agent_platform.service.queue import ceil_schedule_time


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
