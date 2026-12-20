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
from ..service.queue import RQQueue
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

    from rq import Worker as RQWorker

    worker = RQWorker([queue.queue], connection=queue.connection)
    worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()
