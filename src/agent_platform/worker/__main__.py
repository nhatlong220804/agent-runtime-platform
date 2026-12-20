"""Worker entry point: `python -m agent_platform.worker`.

Runs the RQ worker for the `runs` queue. Before consuming jobs it performs the M1 stale-run
recovery primitive (best effort) and re-enqueues recovered run ids.
"""

from __future__ import annotations

import logging

from ..config import Settings
from ..db.repository import SqlRepository, make_engine, make_session_factory
from ..domain.clock import SystemClock
from ..service.queue import RQQueue
from ..service.runs import RunService
from .jobs import QUEUE_NAME

logger = logging.getLogger("agent_platform.worker")


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    repository = SqlRepository(make_session_factory(engine))
    clock = SystemClock()
    queue = RQQueue(settings.redis_url, queue_name=QUEUE_NAME)

    try:
        service = RunService(repository, clock, settings)
        for run_id in service.recover_stale_runs():
            queue.enqueue(run_id)
            logger.info("requeued stale run %s", run_id)
    except Exception as exc:  # recovery is best effort at startup
        logger.warning("stale recovery skipped: %s", exc)

    logger.info(
        "scheduler enabled=%s tick_seconds=%s",
        settings.scheduler_enabled,
        settings.scheduler_tick_seconds,
    )
    if settings.scheduler_enabled:
        from ..scheduler.loop import Scheduler, start_scheduler_thread

        start_scheduler_thread(Scheduler(engine, queue, clock, settings=settings))

    from rq import Worker as RQWorker

    worker = RQWorker([queue.queue], connection=queue.connection)
    worker.work(with_scheduler=True)


if __name__ == "__main__":
    main()
