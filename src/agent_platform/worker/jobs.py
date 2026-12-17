"""RQ job entry point: processes one run id and re-enqueues it after a retry backoff."""

from __future__ import annotations

from ..config import Settings
from ..db.repository import SqlRepository, make_engine, make_session_factory
from ..domain.clock import SystemClock
from ..service.queue import RQQueue
from .worker import Worker

QUEUE_NAME = "runs"


def process_run_job(run_id: str) -> str:
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    try:
        repository = SqlRepository(make_session_factory(engine))
        queue = RQQueue(settings.redis_url, queue_name=QUEUE_NAME)
        worker = Worker(repository, SystemClock(), settings)
        outcome = worker.process_run(run_id)
        if outcome.outcome == "retry_scheduled" and outcome.retry_delay is not None:
            queue.enqueue(run_id, delay_seconds=outcome.retry_delay)
        return outcome.outcome
    finally:
        engine.dispose()
