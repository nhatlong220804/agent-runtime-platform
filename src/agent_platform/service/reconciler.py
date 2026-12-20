"""Redis restart reconciliation (M3-T16).

PostgreSQL is the authority for runs; Redis holds only dispatch jobs. If Redis restarts and
loses in-memory queue/scheduled data, queued runs whose jobs vanished would otherwise sit in
`queued` forever. A reconciler tick selects queued runs whose `available_at` is at least
`RECONCILE_AGE_SECONDS` old, asks the queue which run ids still have a job waiting in the live
queue or scheduled registry, and re-enqueues the rest immediately. The worker's claim guard keeps
duplicate dispatch safe (at-least-once queue, one attempt owner).
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from ..config import Settings
from ..domain.clock import Clock
from ..domain.errors import QueueUnavailable

logger = logging.getLogger("agent_platform.reconciler")
DEFAULT_BATCH_LIMIT = 100


@dataclass(frozen=True)
class ReconcileReport:
    scanned: int = 0
    known_live: int = 0
    requeued: tuple[str, ...] = ()


class Reconciler:
    def __init__(
        self,
        repository: Any,
        queue: Any,
        clock: Clock,
        settings: Settings | None = None,
        *,
        batch_limit: int = DEFAULT_BATCH_LIMIT,
    ) -> None:
        self.repo = repository
        self.queue = queue
        self.clock = clock
        self.settings = settings or Settings()
        self.batch_limit = batch_limit
        self.tick_seconds = self.settings.reconcile_tick_seconds
        self.age_seconds = self.settings.reconcile_age_seconds

    def tick(self) -> ReconcileReport:
        cutoff = self.clock.now() - timedelta(seconds=self.age_seconds)
        candidates = self.repo.list_queued_before(cutoff, limit=self.batch_limit)
        if not candidates:
            return ReconcileReport()
        try:
            live = set(self.queue.pending_run_ids())
        except QueueUnavailable as exc:
            logger.warning(
                "reconciler_lookup_failed error=%s scanned=%d",
                exc,
                len(candidates),
                extra={"event": "reconciler_lookup_failed", "error": str(exc)},
            )
            return ReconcileReport(scanned=len(candidates))
        requeued: list[str] = []
        for run in candidates:
            if run.id in live:
                continue
            try:
                self.queue.enqueue(run.id)
            except QueueUnavailable as exc:
                logger.warning(
                    "reconciler_enqueue_failed run_id=%s error=%s run stays queued",
                    run.id,
                    exc,
                    extra={
                        "event": "reconciler_enqueue_failed",
                        "run_id": run.id,
                        "error": str(exc),
                    },
                )
                continue
            requeued.append(run.id)
            logger.warning(
                "reconciler_requeued_lost_run run_id=%s cutoff=%s",
                run.id,
                cutoff.isoformat(),
                extra={
                    "event": "reconciler_requeued_lost_run",
                    "run_id": run.id,
                },
            )
        return ReconcileReport(
            scanned=len(candidates),
            known_live=len(live),
            requeued=tuple(requeued),
        )

    def run_forever(self, stop_event: Any = None) -> None:
        stop = stop_event or threading.Event()
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception(
                    "reconciler tick failed",
                    extra={"event": "reconciler_tick_failed"},
                )
            stop.wait(self.tick_seconds)


def start_reconciler_thread(reconciler: Any) -> threading.Thread:
    thread = threading.Thread(
        target=reconciler.run_forever, name="agent-reconciler", daemon=True
    )
    thread.start()
    return thread
