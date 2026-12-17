"""Retry backoff and deadline math (deterministic, injectable clock)."""

from __future__ import annotations

from datetime import datetime, timedelta


def compute_backoff(attempt: int, base_seconds: float, cap_seconds: float) -> float:
    """Exponential backoff for the attempt that just failed.

    `attempt` counts actual starts (1-based): the first failure is attempt 1 and waits `base`.
    """
    if attempt < 1:
        raise ValueError("attempt must be >= 1")
    if base_seconds < 0 or cap_seconds < 0:
        raise ValueError("base and cap must be >= 0")
    return float(min(base_seconds * (2 ** (attempt - 1)), cap_seconds))


def deadline_for(now: datetime, timeout_seconds: int) -> datetime:
    return now + timedelta(seconds=timeout_seconds)


def is_past_deadline(now: datetime, deadline_at: datetime) -> bool:
    return now > deadline_at
