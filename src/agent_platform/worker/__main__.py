"""Worker entry point: `python -m agent_platform.worker`.

Runs the RQ worker for the `runs` queue and starts the scheduler and reaper background roles
when enabled by `SCHEDULER_ENABLED` / `REAPER_ENABLED`. Flags and intervals are logged once.
"""

from __future__ import annotations

import logging

from ..config import Settings
from ..db.repository import SqlRepository, make_engine, make_session_factory
from ..domain.clock import SystemClock
from ..observability.logs import configure_json_logging
from ..service.queue import RQQueue, rq_worker_class
from ..service.retry_scheduler import RetryScheduler, start_retry_scheduler_thread
from .jobs import QUEUE_NAME

logger = logging.getLogger("agent_platform.worker")


def main() -> None:
    configure_json_logging(component="worker", level=logging.INFO)
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    repository = SqlRepository(make_session_factory(engine))
    clock = SystemClock()
    queue = RQQueue(settings.redis_url, queue_name=QUEUE_NAME)

    logger.info(
        "scheduler enabled=%s tick_seconds=%s",
        settings.scheduler_enabled,
        settings.scheduler_tick_seconds,
        extra={"event": "scheduler_flag"},
    )
    if settings.scheduler_enabled:
        from ..scheduler.loop import Scheduler, start_scheduler_thread

        start_scheduler_thread(Scheduler(engine, queue, clock, settings=settings))

    logger.info(
        "reaper enabled=%s tick_seconds=%s grace_seconds=%s",
        settings.reaper_enabled,
        settings.reaper_tick_seconds,
        settings.reaper_grace_seconds,
        extra={"event": "reaper_flag"},
    )
    if settings.reaper_enabled:
        from ..service.reaper import Reaper, start_reaper_thread

        start_reaper_thread(Reaper(repository, clock, settings, queue=queue))

    logger.info(
        "reconciler enabled=%s tick_seconds=%s age_seconds=%s",
        settings.reconcile_enabled,
        settings.reconcile_tick_seconds,
        settings.reconcile_age_seconds,
        extra={"event": "reconciler_flag"},
    )
    if settings.reconcile_enabled:
        from ..service.reconciler import Reconciler, start_reconciler_thread

        start_reconciler_thread(Reconciler(repository, queue, clock, settings))

    retry_scheduler = RetryScheduler(queue, queue_name=QUEUE_NAME)
    logger.info(
        "retry scheduler enabled tick_seconds=%s lock_ttl_seconds=%s",
        retry_scheduler.tick_seconds,
        retry_scheduler.lock_ttl_seconds,
        extra={"event": "retry_scheduler_flag"},
    )
    start_retry_scheduler_thread(retry_scheduler)

    # Delayed retry jobs are scheduled by RetryScheduler above, not RQ's startup-only
    # scheduler process, so failover does not depend on which worker restarted.
    worker_class = rq_worker_class(simple_worker=settings.rq_simple_worker)
    worker = worker_class([queue.queue], connection=queue.connection)
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    main()
