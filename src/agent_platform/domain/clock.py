"""Injectable clock so timeout/retry/recovery tests are deterministic.

Correctness tests use FakeClock (sleep advances virtual time). Wall-clock sleeps appear only
in a real worker process with SystemClock.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime: ...
    def sleep(self, seconds: float) -> None: ...


def utcnow() -> datetime:
    return datetime.now(UTC)


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            time.sleep(seconds)


class FakeClock:
    """Deterministic clock: `sleep` advances virtual time by the requested amount."""

    def __init__(self, start: datetime | None = None) -> None:
        self._now = start or datetime(2026, 1, 1, 9, 0, 0, tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self._now = self._now + timedelta(seconds=seconds)

    def advance(self, seconds: float) -> None:
        self.sleep(seconds)

    def set(self, moment: datetime) -> None:
        self._now = moment
