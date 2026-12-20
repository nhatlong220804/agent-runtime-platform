"""PostgreSQL-backed cron scheduler loop (M3-T02).

One tick takes a session-level advisory lock on a dedicated autocommit connection, selects due
enabled schedules with `FOR UPDATE SKIP LOCKED LIMIT <batch_limit>`, creates one run per due slot
with the deterministic cron trigger key, advances `next_run_at` to the next slot strictly after
the current clock time (no catch-up burst), commits, enqueues created run ids and releases the
lock. A second scheduler instance returns an idle report while the lock is held.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from ..config import Settings
from ..db.models import RunRow, ScheduleRow
from ..db.repository import event_row_from_domain, run_row_from_domain
from ..domain.clock import Clock
from ..domain.errors import QueueUnavailable
from ..domain.models import new_run
from ..observability.metrics import Metrics, noop_metrics
from .cron import cron_trigger_key, next_cron_occurrence

logger = logging.getLogger("agent_platform.scheduler")

# Fixed PostgreSQL advisory lock key for the scheduler role (session-level lock).
SCHEDULER_LOCK_ID = 4_810_210_002
DEFAULT_BATCH_LIMIT = 20


@dataclass(frozen=True)
class TickReport:
    locked: bool
    due: int = 0
    created: tuple[str, ...] = ()
    duplicates: int = 0


class Scheduler:
    def __init__(
        self,
        engine: Any,
        queue: Any,
        clock: Clock,
        *,
        tick_seconds: float = 1.0,
        batch_limit: int = DEFAULT_BATCH_LIMIT,
        settings: Settings | None = None,
        metrics: Metrics | None = None,
    ) -> None:
        self.engine = engine
        self.queue = queue
        self.clock = clock
        if settings is not None:
            tick_seconds = settings.scheduler_tick_seconds
        self.tick_seconds = tick_seconds
        self.batch_limit = batch_limit
        self.metrics = metrics if metrics is not None else noop_metrics()
        self._session_factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    def tick(self) -> TickReport:
        now = self.clock.now()
        with self.engine.connect() as lock_conn:
            lock_conn.execution_options(isolation_level="AUTOCOMMIT")
            acquired = bool(
                lock_conn.execute(
                    text("SELECT pg_try_advisory_lock(:lock_id)"),
                    {"lock_id": SCHEDULER_LOCK_ID},
                ).scalar_one()
            )
            if not acquired:
                return TickReport(locked=False)
            try:
                report = self._process_batch(now)
                for _ in report.created:
                    self.metrics.record_run_created("cron")
                if report.created:
                    self._enqueue(report.created)
                return report
            finally:
                lock_conn.execute(
                    text("SELECT pg_advisory_unlock(:lock_id)"),
                    {"lock_id": SCHEDULER_LOCK_ID},
                )

    def run_forever(self, stop_event: Any = None) -> None:
        stop = stop_event or threading.Event()
        while not stop.is_set():
            try:
                self.tick()
            except Exception:
                logger.exception(
                    "scheduler tick failed", extra={"event": "scheduler_tick_failed"}
                )
            stop.wait(self.tick_seconds)

    def _process_batch(self, now: datetime) -> TickReport:
        with self._session_factory() as session:
            rows = (
                session.execute(
                    select(ScheduleRow)
                    .where(ScheduleRow.enabled.is_(True), ScheduleRow.next_run_at <= now)
                    .order_by(ScheduleRow.next_run_at.asc(), ScheduleRow.id.asc())
                    .limit(self.batch_limit)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            if not rows:
                return TickReport(locked=True)

            created: list[str] = []
            duplicates = 0
            for row in rows:
                due_slot = row.next_run_at
                trigger_key = cron_trigger_key(row.id, due_slot, row.agent_version)
                existing_id = session.execute(
                    select(RunRow.id).where(RunRow.trigger_key == trigger_key)
                ).scalar_one_or_none()
                if existing_id is not None:
                    duplicates += 1
                    logger.warning(
                        "scheduler_deduplicated schedule_id=%s slot=%s trigger_key=%s",
                        row.id,
                        due_slot.isoformat(),
                        trigger_key,
                        extra={
                            "event": "scheduler_deduplicated",
                            "schedule_id": row.id,
                            "slot": due_slot.isoformat(),
                        },
                    )
                else:
                    run, events = new_run(
                        agent_name=row.agent_name,
                        agent_version=row.agent_version,
                        input=row.input or {},
                        timeout_seconds=row.timeout_seconds,
                        max_attempts=row.max_attempts,
                        idempotency_key=trigger_key,
                        now=now,
                        trigger_type="cron",
                        trigger_key=trigger_key,
                        schedule_id=row.id,
                    )
                    session.add(run_row_from_domain(run))
                    session.flush()
                    for seq, event in enumerate(events, start=1):
                        session.add(event_row_from_domain(event, seq))
                    created.append(run.id)

                skipped_local: list[datetime] = []
                next_run = next_cron_occurrence(
                    row.cron_expr,
                    row.timezone,
                    after=now,
                    on_skipped=skipped_local.append,
                )
                for wall in skipped_local:
                    logger.warning(
                        "scheduler_skipped_nonexistent_local_slot "
                        "schedule_id=%s timezone=%s slot_local=%s",
                        row.id,
                        row.timezone,
                        wall.isoformat(),
                        extra={
                            "event": "scheduler_skipped_nonexistent_local_slot",
                            "schedule_id": row.id,
                            "timezone": row.timezone,
                            "slot_local": wall.isoformat(),
                        },
                    )
                first_after_due = next_cron_occurrence(
                    row.cron_expr, row.timezone, after=due_slot
                )
                if first_after_due < next_run:
                    logger.warning(
                        "scheduler_skipped_missed_slots schedule_id=%s due_slot=%s "
                        "first_skipped_slot=%s next_run_at=%s",
                        row.id,
                        due_slot.isoformat(),
                        first_after_due.isoformat(),
                        next_run.isoformat(),
                        extra={
                            "event": "scheduler_skipped_missed_slots",
                            "schedule_id": row.id,
                            "due_slot": due_slot.isoformat(),
                            "first_skipped_slot": first_after_due.isoformat(),
                            "next_run_at": next_run.isoformat(),
                        },
                    )
                row.last_slot_utc = due_slot
                row.next_run_at = next_run
                row.updated_at = now

            session.commit()
            return TickReport(
                locked=True,
                due=len(rows),
                created=tuple(created),
                duplicates=duplicates,
            )

    def _enqueue(self, run_ids: tuple[str, ...]) -> None:
        for run_id in run_ids:
            try:
                self.queue.enqueue(run_id)
            except QueueUnavailable as exc:
                logger.warning(
                    "scheduler_enqueue_failed run_id=%s error=%s run stays queued",
                    run_id,
                    exc,
                    extra={
                        "event": "scheduler_enqueue_failed",
                        "run_id": run_id,
                        "error": str(exc),
                    },
                )


def start_scheduler_thread(scheduler: Any) -> threading.Thread:
    thread = threading.Thread(
        target=scheduler.run_forever, name="agent-scheduler", daemon=True
    )
    thread.start()
    return thread
