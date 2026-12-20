"""Lease-expiry reaper (M3-T08).

Selects running runs whose `lease_expires_at < now - REAPER_GRACE_SECONDS` and applies the
recovery policy from docs/design/003 §5.3:

- cancel requested on an expired lease -> cancelled;
- attempts exhausted -> failed with `error_code='lease_expired'`;
- otherwise -> queued with exponential backoff (`available_at = now + backoff(attempt)`),
  events `run.recovered` + `run.retry_scheduled`, then the run id is enqueued with that delay.

Every update is guarded by status + row_version + the candidate's `attempt_token` and
`lease_expires_at` equality conditions, so a racing reaper, worker completion or late heartbeat
wins instead of being overwritten and the loser emits no events.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ..config import Settings
from ..domain.clock import Clock
from ..domain.errors import QueueUnavailable
from ..domain.models import (
    EV_CANCELLED,
    EV_FAILED,
    EV_RECOVERED,
    EV_RETRY_SCHEDULED,
    Run,
    new_event,
)
from ..domain.retry import compute_backoff
from ..domain.status import RunStatus
from ..observability.metrics import Metrics, noop_metrics

logger = logging.getLogger("agent_platform.reaper")
DEFAULT_BATCH_LIMIT = 100


@dataclass(frozen=True)
class ReaperReport:
    requeued: tuple[str, ...] = ()
    failed: tuple[str, ...] = ()
    cancelled: tuple[str, ...] = ()

    @property
    def recovered(self) -> tuple[str, ...]:
        return self.requeued + self.failed + self.cancelled


class Reaper:
    def __init__(
        self,
        repository: Any,
        clock: Clock,
        settings: Settings | None = None,
        *,
        queue: Any = None,
        batch_limit: int = DEFAULT_BATCH_LIMIT,
        metrics: Metrics | None = None,
    ) -> None:
        self.repo = repository
        self.clock = clock
        self.settings = settings or Settings()
        self.queue = queue
        self.batch_limit = batch_limit
        self.metrics = metrics if metrics is not None else noop_metrics()
        self.tick_seconds = self.settings.reaper_tick_seconds

    def tick(self) -> ReaperReport:
        now = self.clock.now()
        cutoff = now - timedelta(seconds=self.settings.reaper_grace_seconds)
        candidates = self.repo.list_expired_leases(cutoff, limit=self.batch_limit)
        requeued: list[tuple[str, float]] = []
        failed: list[str] = []
        cancelled: list[str] = []
        for run in candidates:
            outcome = self._recover_one(run, now)
            if outcome is None:
                continue
            kind, delay = outcome
            if kind == "requeued":
                requeued.append((run.id, delay))
                self.metrics.record_stale_recovery("requeued")
            elif kind == "failed":
                failed.append(run.id)
                self.metrics.record_stale_recovery("failed")
                self.metrics.record_terminal(
                    status="failed",
                    error_code="lease_expired",
                    duration_seconds=(now - run.created_at).total_seconds(),
                    attempts=run.attempt,
                )
            elif kind == "cancelled":
                cancelled.append(run.id)
                self.metrics.record_stale_recovery("cancelled")
                self.metrics.record_terminal(
                    status="cancelled",
                    error_code=None,
                    duration_seconds=(now - run.created_at).total_seconds(),
                    attempts=run.attempt,
                )

        if requeued and self.queue is not None:
            for run_id, delay in requeued:
                try:
                    self.queue.enqueue(run_id, delay_seconds=delay)
                except QueueUnavailable as exc:
                    logger.warning(
                        "reaper_enqueue_failed run_id=%s error=%s run stays queued",
                        run_id,
                        exc,
                        extra={
                            "event": "reaper_enqueue_failed",
                            "run_id": run_id,
                            "error": str(exc),
                        },
                    )
        return ReaperReport(
            requeued=tuple(run_id for run_id, _ in requeued),
            failed=tuple(failed),
            cancelled=tuple(cancelled),
        )

    def _recover_one(self, run: Run, now: datetime) -> tuple[str, float] | None:
        extra_conditions = {
            "attempt_token": run.attempt_token,
            "lease_expires_at": run.lease_expires_at,
        }
        clear_lease = {
            "attempt_token": None,
            "lease_owner": None,
            "lease_expires_at": None,
        }

        if run.cancel_requested:
            updated = self.repo.guarded_update(
                run.id,
                expected_row_version=run.row_version,
                expected_status=RunStatus.RUNNING,
                changes={
                    "status": RunStatus.CANCELLED,
                    "finished_at": now,
                    **clear_lease,
                },
                events=[
                    new_event(
                        run_id=run.id,
                        event_type=EV_RECOVERED,
                        created_at=now,
                        from_status=RunStatus.RUNNING,
                        to_status=RunStatus.CANCELLED,
                        attempt=run.attempt,
                        code="lease_expired",
                        message="worker lease expired with cancel requested",
                    ),
                    new_event(
                        run_id=run.id,
                        event_type=EV_CANCELLED,
                        created_at=now,
                        from_status=RunStatus.RUNNING,
                        to_status=RunStatus.CANCELLED,
                        attempt=run.attempt,
                        code="lease_expired",
                        details={"reason": "lease_expired_cancel_requested"},
                    ),
                ],
                now=now,
                extra_conditions=extra_conditions,
            )
            return None if updated is None else ("cancelled", 0.0)

        if run.attempt >= run.max_attempts:
            message = "worker lease expired after final attempt"
            updated = self.repo.guarded_update(
                run.id,
                expected_row_version=run.row_version,
                expected_status=RunStatus.RUNNING,
                changes={
                    "status": RunStatus.FAILED,
                    "finished_at": now,
                    "error_code": "lease_expired",
                    "error_message": message,
                    **clear_lease,
                },
                events=[
                    new_event(
                        run_id=run.id,
                        event_type=EV_RECOVERED,
                        created_at=now,
                        from_status=RunStatus.RUNNING,
                        to_status=RunStatus.FAILED,
                        attempt=run.attempt,
                        code="lease_expired",
                        message=message,
                    ),
                    new_event(
                        run_id=run.id,
                        event_type=EV_FAILED,
                        created_at=now,
                        from_status=RunStatus.RUNNING,
                        to_status=RunStatus.FAILED,
                        attempt=run.attempt,
                        code="lease_expired",
                        message=message,
                    ),
                ],
                now=now,
                extra_conditions=extra_conditions,
            )
            return None if updated is None else ("failed", 0.0)

        delay = compute_backoff(
            run.attempt,
            self.settings.run_retry_base_seconds,
            self.settings.run_retry_cap_seconds,
        )
        available_at = now + timedelta(seconds=delay)
        message = "worker lease expired; run requeued with backoff"
        updated = self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.RUNNING,
            changes={
                "status": RunStatus.QUEUED,
                "available_at": available_at,
                "heartbeat_at": None,
                "deadline_at": None,
                **clear_lease,
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_RECOVERED,
                    created_at=now,
                    from_status=RunStatus.RUNNING,
                    to_status=RunStatus.QUEUED,
                    attempt=run.attempt,
                    code="lease_expired",
                    message=message,
                ),
                new_event(
                    run_id=run.id,
                    event_type=EV_RETRY_SCHEDULED,
                    created_at=now,
                    from_status=RunStatus.RUNNING,
                    to_status=RunStatus.QUEUED,
                    attempt=run.attempt,
                    code="lease_expired",
                    message=message,
                    details={
                        "available_at": available_at.isoformat(),
                        "next_attempt": run.attempt + 1,
                        "backoff_seconds": delay,
                    },
                ),
            ],
            now=now,
            extra_conditions=extra_conditions,
        )
        return None if updated is None else ("requeued", delay)

    def run_forever(self, stop_event: Any = None) -> None:
        stop = stop_event or threading.Event()
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception(
                    "reaper tick failed", extra={"event": "reaper_tick_failed"}
                )
            stop.wait(self.tick_seconds)


def start_reaper_thread(reaper: Any) -> threading.Thread:
    thread = threading.Thread(
        target=reaper.run_forever, name="agent-reaper", daemon=True
    )
    thread.start()
    return thread
