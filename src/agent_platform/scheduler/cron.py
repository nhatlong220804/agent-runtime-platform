"""Five-field POSIX cron parsing, slot math and deterministic cron trigger keys (M3-T02/T03).

The scheduler evaluates a 5-field expression (`minute hour day-of-month month day-of-week`) in
the schedule's IANA timezone. `next_cron_occurrence` returns the earliest UTC instant strictly
after `after`, with DST semantics from docs/adr/004:

- a repeated local wall time (DST fall-back) yields two distinct UTC slots, emitted in
  chronological UTC order;
- a nonexistent local wall time (DST spring-forward) is skipped and reported through the
  optional `on_skipped` callback so the scheduler can log a warning.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class CronExpressionError(ValueError):
    """Invalid cron expression, timezone, or slot input."""


@dataclass(frozen=True)
class CronSpec:
    minutes: tuple[int, ...]
    hours: tuple[int, ...]
    days: tuple[int, ...]
    months: tuple[int, ...]
    weekdays: tuple[int, ...]  # 0 = Sunday .. 6 = Saturday
    dom_restricted: bool
    dow_restricted: bool

    def matches_day(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        dom_match = day.day in self.days
        dow_match = (day.isoweekday() % 7) in self.weekdays
        if self.dom_restricted and self.dow_restricted:
            return dom_match or dow_match
        if self.dom_restricted:
            return dom_match
        if self.dow_restricted:
            return dow_match
        return True


def _parse_field(raw: str, lo: int, hi: int, *, normalize=None) -> tuple[int, ...]:
    text = raw.strip()
    if not text:
        raise CronExpressionError("empty cron field")
    values: set[int] = set()
    for part in text.split(","):
        if not part:
            raise CronExpressionError(f"empty cron list item in {raw!r}")
        if part.count("/") > 1:
            raise CronExpressionError(f"invalid cron step in {part!r}")
        if "/" in part:
            base, step_text = part.split("/")
            try:
                step = int(step_text)
            except ValueError as exc:
                raise CronExpressionError(f"invalid cron step in {part!r}") from exc
            if step < 1:
                raise CronExpressionError(f"cron step must be >= 1 in {part!r}")
        else:
            base, step = part, 1

        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            pieces = base.split("-")
            if len(pieces) != 2:
                raise CronExpressionError(f"invalid cron range in {part!r}")
            try:
                start, end = int(pieces[0]), int(pieces[1])
            except ValueError as exc:
                raise CronExpressionError(f"invalid cron range in {part!r}") from exc
            if start < lo or end > hi or start > end:
                raise CronExpressionError(f"cron range out of bounds in {part!r}")
        else:
            try:
                value = int(base)
            except ValueError as exc:
                raise CronExpressionError(f"invalid cron value in {part!r}") from exc
            if value < lo or value > hi:
                raise CronExpressionError(f"cron value out of bounds in {part!r}")
            if "/" in part:
                start, end = value, hi
            else:
                start = end = value

        for value in range(start, end + 1, step):
            if normalize is not None:
                value = normalize(value)
            values.add(value)
    if not values:
        raise CronExpressionError(f"cron field {raw!r} selects no values")
    return tuple(sorted(values))


def parse_cron(expression: str) -> CronSpec:
    if not isinstance(expression, str) or not expression.strip():
        raise CronExpressionError("cron expression must be a non-empty string")
    fields = expression.split()
    if len(fields) != 5:
        raise CronExpressionError("cron expression must have exactly 5 fields")
    minutes = _parse_field(fields[0], 0, 59)
    hours = _parse_field(fields[1], 0, 23)
    days = _parse_field(fields[2], 1, 31)
    months = _parse_field(fields[3], 1, 12)
    weekdays = _parse_field(
        fields[4], 0, 7, normalize=lambda value: 0 if value == 7 else value
    )
    return CronSpec(
        minutes=minutes,
        hours=hours,
        days=days,
        months=months,
        weekdays=weekdays,
        dom_restricted=fields[2].strip() != "*",
        dow_restricted=fields[4].strip() != "*",
    )


def _zone(name: str) -> ZoneInfo:
    if not isinstance(name, str) or not name.strip():
        raise CronExpressionError("timezone must be a non-empty IANA name")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise CronExpressionError(f"unknown timezone: {name}") from exc


def _day_candidates(
    day: date,
    spec: CronSpec,
    tz: ZoneInfo,
    *,
    after_local_naive: datetime,
    on_skipped: Callable[[datetime], None] | None,
) -> list[datetime]:
    """All valid UTC instants for matching local wall times on `day`, sorted chronologically."""
    candidates: list[datetime] = []
    for hour in spec.hours:
        for minute in spec.minutes:
            wall = datetime(day.year, day.month, day.day, hour, minute)
            valid = False
            seen: set[datetime] = set()
            for fold in (0, 1):
                aware = wall.replace(tzinfo=tz, fold=fold)
                instant = aware.astimezone(UTC)
                roundtrip = instant.astimezone(tz)
                if roundtrip.replace(tzinfo=None) == wall:
                    valid = True
                    if instant not in seen:
                        seen.add(instant)
                        candidates.append(instant)
            if not valid and on_skipped is not None and wall > after_local_naive:
                on_skipped(wall)
    candidates.sort()
    return candidates


def next_cron_occurrence(
    expression: str,
    timezone: str,
    after: datetime,
    *,
    on_skipped: Callable[[datetime], None] | None = None,
) -> datetime:
    """Return the earliest matching UTC instant strictly after `after`.

    `on_skipped`, when given, receives each naive local wall time that matched the expression but
    did not exist because of a DST spring-forward transition (and was after the local `after`).
    """
    if after.tzinfo is None:
        raise CronExpressionError("after must be timezone-aware")
    spec = parse_cron(expression)
    tz = _zone(timezone)
    after_utc = after.astimezone(UTC)
    local_after = after_utc.astimezone(tz)
    after_local_naive = local_after.replace(tzinfo=None)
    start_date = local_after.date()
    max_days = 366 * 5 + 1
    for offset in range(max_days):
        day = start_date + timedelta(days=offset)
        if not spec.matches_day(day):
            continue
        for instant in _day_candidates(
            day,
            spec,
            tz,
            after_local_naive=after_local_naive,
            on_skipped=on_skipped,
        ):
            if instant > after_utc:
                return instant
    raise CronExpressionError("cron expression has no occurrence within 5 years")


def cron_trigger_key(schedule_id: str, scheduled_slot_utc: datetime, agent_version: str) -> str:
    """Deterministic key: sha256("cron|<schedule_id>|<slot_utc_iso>|<agent_version>")."""
    if scheduled_slot_utc.tzinfo is None:
        raise CronExpressionError("scheduled_slot_utc must be timezone-aware")
    slot_iso = scheduled_slot_utc.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    material = f"cron|{schedule_id}|{slot_iso}|{agent_version}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()
