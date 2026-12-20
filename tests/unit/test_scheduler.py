from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from agent_platform.scheduler.cron import (
    CronExpressionError,
    cron_trigger_key,
    next_cron_occurrence,
    parse_cron,
)
from agent_platform.scheduler.loop import Scheduler, start_scheduler_thread

UTC_DT = UTC


def test_cron_trigger_key_matches_frozen_formula():
    slot = datetime(2026, 1, 1, 9, 5, tzinfo=UTC)
    expected = hashlib.sha256(b"cron|sched-1|2026-01-01T09:05:00Z|0.1.0").hexdigest()
    key = cron_trigger_key("sched-1", slot, "0.1.0")
    assert key == expected
    assert len(key) == 64


def test_cron_trigger_key_normalizes_slot_to_utc_and_is_field_sensitive():
    slot_utc = datetime(2026, 1, 1, 9, 5, tzinfo=UTC)
    slot_offset = datetime(2026, 1, 1, 16, 5, tzinfo=timezone_from_hours(7))
    assert cron_trigger_key("sched-1", slot_offset, "0.1.0") == cron_trigger_key(
        "sched-1", slot_utc, "0.1.0"
    )
    base = cron_trigger_key("sched-1", slot_utc, "0.1.0")
    assert cron_trigger_key("sched-2", slot_utc, "0.1.0") != base
    assert cron_trigger_key("sched-1", slot_utc + timedelta(minutes=5), "0.1.0") != base
    assert cron_trigger_key("sched-1", slot_utc, "0.2.0") != base


def timezone_from_hours(hours: int):
    from datetime import timezone

    return timezone(timedelta(hours=hours))


def test_parse_cron_accepts_fields_steps_lists_and_ranges():
    spec = parse_cron("*/5 0-23/2 1,15 * 1-5")
    assert spec.minutes == (0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55)
    assert spec.hours == (0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22)
    assert spec.days == (1, 15)
    assert spec.months == tuple(range(1, 13))
    assert spec.weekdays == (1, 2, 3, 4, 5)
    # 7 is Sunday and normalizes to 0
    assert parse_cron("0 0 * * 7").weekdays == (0,)


@pytest.mark.parametrize(
    "expr",
    [
        "",
        "* * * *",
        "* * * * * *",
        "60 * * * *",
        "* 24 * * *",
        "* * 0 * *",
        "* * 32 * *",
        "* * * 0 *",
        "* * * 13 *",
        "* * * * 8",
        "*/0 * * * *",
        "5-1 * * * *",
        "abc * * * *",
    ],
)
def test_parse_cron_rejects_invalid_expressions(expr):
    with pytest.raises(CronExpressionError):
        parse_cron(expr)


def test_next_cron_occurrence_every_five_minutes_is_strictly_after():
    def nxt(after):
        return next_cron_occurrence("*/5 * * * *", "UTC", after)

    assert nxt(datetime(2026, 1, 1, 9, 0, tzinfo=UTC)) == datetime(
        2026, 1, 1, 9, 5, tzinfo=UTC
    )
    assert nxt(datetime(2026, 1, 1, 9, 2, 30, tzinfo=UTC)) == datetime(
        2026, 1, 1, 9, 5, tzinfo=UTC
    )
    assert nxt(datetime(2026, 1, 1, 9, 5, tzinfo=UTC)) == datetime(
        2026, 1, 1, 9, 10, tzinfo=UTC
    )


def test_next_cron_occurrence_respects_iana_timezone_offset():
    # 09:00 in Asia/Ho_Chi_Minh (+07:00) is 02:00 UTC.
    assert next_cron_occurrence(
        "0 9 * * *", "Asia/Ho_Chi_Minh", datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    ) == datetime(2026, 1, 1, 2, 0, tzinfo=UTC)
    assert next_cron_occurrence(
        "0 9 * * *", "Asia/Ho_Chi_Minh", datetime(2026, 1, 1, 2, 0, tzinfo=UTC)
    ) == datetime(2026, 1, 2, 2, 0, tzinfo=UTC)


def test_next_cron_occurrence_weekday_expression_skips_weekend():
    # 2026-01-02 is Friday; next weekday 09:00 is Monday 2026-01-05.
    assert next_cron_occurrence(
        "0 9 * * 1-5", "UTC", datetime(2026, 1, 2, 9, 0, tzinfo=UTC)
    ) == datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


def test_next_cron_occurrence_rejects_impossible_expression_and_unknown_timezone():
    with pytest.raises(CronExpressionError):
        next_cron_occurrence("0 0 31 2 *", "UTC", datetime(2026, 1, 1, tzinfo=UTC))
    with pytest.raises(CronExpressionError):
        next_cron_occurrence(
            "0 * * * *", "Mars/Olympus", datetime(2026, 1, 1, tzinfo=UTC)
        )


def test_next_cron_occurrence_combines_dom_and_dow_with_or_semantics():
    # Both day-of-month and day-of-week are restricted: POSIX matches either field.
    assert next_cron_occurrence(
        "0 0 1 * 1", "UTC", datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    ) == datetime(2026, 1, 5, 0, 0, tzinfo=UTC)  # first Monday
    assert next_cron_occurrence(
        "0 0 1 * 1", "UTC", datetime(2026, 1, 31, 0, 0, tzinfo=UTC)
    ) == datetime(2026, 2, 1, 0, 0, tzinfo=UTC)  # first day of month
    # Only one field restricted: the other is ignored.
    assert next_cron_occurrence(
        "0 0 15 * *", "UTC", datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    ) == datetime(2026, 1, 15, 0, 0, tzinfo=UTC)
    assert next_cron_occurrence(
        "0 0 * * 1", "UTC", datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    ) == datetime(2026, 1, 5, 0, 0, tzinfo=UTC)


def test_next_cron_occurrence_emits_both_fall_back_slots_in_order():
    # America/New_York 2026-11-01: clocks go back at 02:00 EDT; 01:30 local happens twice:
    # 05:30Z (EDT) and 06:30Z (EST).
    after_first = datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    first = next_cron_occurrence(
        "30 1 * * *", "America/New_York", datetime(2026, 11, 1, 4, 0, tzinfo=UTC)
    )
    assert first == after_first
    second = next_cron_occurrence("30 1 * * *", "America/New_York", first)
    assert second == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    third = next_cron_occurrence("30 1 * * *", "America/New_York", second)
    assert third == datetime(2026, 11, 2, 6, 30, tzinfo=UTC)  # 01:30 EST next day


def test_next_cron_occurrence_orders_minutes_across_repeated_hour():
    # 01:00, 01:30 in EDT then 01:00, 01:30 in EST (chronological UTC order).
    spec = "0,30 1 * * *"
    tz = "America/New_York"
    assert next_cron_occurrence(spec, tz, datetime(2026, 11, 1, 5, 15, tzinfo=UTC)) == (
        datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    )
    assert next_cron_occurrence(spec, tz, datetime(2026, 11, 1, 5, 30, tzinfo=UTC)) == (
        datetime(2026, 11, 1, 6, 0, tzinfo=UTC)
    )
    assert next_cron_occurrence(spec, tz, datetime(2026, 11, 1, 6, 0, tzinfo=UTC)) == (
        datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
    )


def test_next_cron_occurrence_skips_nonexistent_spring_forward_slot_and_reports_it():
    # America/New_York 2026-03-08: 02:00 jumps to 03:00, so 02:30 local does not exist.
    # 2026-03-07 02:30 EST = 07:30Z; next valid slot is 2026-03-09 02:30 EDT = 06:30Z.
    skipped: list[datetime] = []
    result = next_cron_occurrence(
        "30 2 * * *",
        "America/New_York",
        datetime(2026, 3, 7, 7, 30, tzinfo=UTC),
        on_skipped=skipped.append,
    )
    assert result == datetime(2026, 3, 9, 6, 30, tzinfo=UTC)
    assert skipped == [datetime(2026, 3, 8, 2, 30)]  # naive local wall time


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


class _StubScheduler(Scheduler):
    def __init__(self, tick_fn, tick_seconds: float = 1.0) -> None:
        self._tick_fn = tick_fn
        self.tick_seconds = tick_seconds
        self.tick_calls = 0

    def tick(self):
        self.tick_calls += 1
        return self._tick_fn(self.tick_calls)


def test_run_forever_ticks_until_stop_event():
    seen: list[int] = []
    scheduler = _StubScheduler(lambda n: seen.append(n), tick_seconds=0.5)
    stop = _FakeStop(remaining_waits=2)
    scheduler.run_forever(stop)  # type: ignore[arg-type]
    assert seen == [1, 2]
    assert stop.waits == [0.5, 0.5]


def test_run_forever_logs_tick_failure_and_keeps_looping(caplog):
    attempts: list[int] = []

    def tick(n):
        attempts.append(n)
        if n == 1:
            raise RuntimeError("database unavailable (test)")
        return None

    scheduler = _StubScheduler(tick, tick_seconds=0.25)
    stop = _FakeStop(remaining_waits=2)
    with caplog.at_level("ERROR", logger="agent_platform.scheduler"):
        scheduler.run_forever(stop)  # type: ignore[arg-type]
    assert attempts == [1, 2]
    assert any("scheduler tick failed" in record.message for record in caplog.records)


def test_start_scheduler_thread_runs_scheduler_as_daemon():
    import threading

    done = threading.Event()

    class FakeScheduler:
        def run_forever(self) -> None:
            done.set()

    thread = start_scheduler_thread(FakeScheduler())  # type: ignore[arg-type]
    assert thread.daemon is True
    assert done.wait(timeout=2.0)
    thread.join(timeout=2.0)
    assert not thread.is_alive()
