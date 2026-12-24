"""Queue adapter contract and the Redis/RQ implementation.

The queue carries run UUIDs only — never the authoritative run document. PostgreSQL remains
the source of truth. A test fake lives in tests/conftest.py.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from ..domain.errors import QueueUnavailable
from ..observability.tracing import current_traceparent

DEFAULT_JOB_PATH = "agent_platform.worker.jobs.process_run_job"
DEFAULT_RESUME_JOB_PATH = "agent_platform.worker.jobs.process_resume_job"
DEFAULT_DIFF_JOB_PATH = "agent_platform.diff.worker.process_diff_job"
DIFF_QUEUE_NAME = "diffs"
DIFF_JOB_TIMEOUT_SECONDS = 7300


def rq_worker_class(
    os_name: str | None = None, *, simple_worker: bool = False
) -> Any:
    """Forking RQ Worker on POSIX; SimpleWorker on Windows or when configured.

    `SimpleWorker` executes jobs in-process (no `os.fork`), which also lets a worker keep
    expensive in-process caches (e.g. the RAG retrieval index) across run jobs.
    """
    effective = os.name if os_name is None else os_name
    if effective == "nt" or simple_worker:
        from rq import SimpleWorker

        return SimpleWorker
    from rq import Worker

    return Worker


def ceil_schedule_time(now: datetime, delay_seconds: float) -> datetime:
    """Return `now + delay_seconds` rounded up to a whole UTC second.

    RQ's ScheduledJobRegistry scores jobs by integer epoch seconds (floor via
    `utctimetuple`), so a raw `now + delay` can become due up to ~1 s *before* the run's
    PostgreSQL `available_at`. A worker that claims right then sees `available_at > now`,
    skips the job, and the run stays queued with no live job. Rounding up guarantees the
    scheduled score is never earlier than the target time.
    """
    target = now + timedelta(seconds=delay_seconds)
    if target.microsecond:
        return target.replace(microsecond=0) + timedelta(seconds=1)
    return target


class Queue(Protocol):
    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None: ...
    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None: ...
    def enqueue_diff(self, diff_id: str) -> None: ...
    def ping(self) -> bool: ...


class RQQueue:
    """Thin RQ adapter. Connection is lazy so importing the API needs no Redis."""

    def __init__(
        self,
        redis_url: str,
        *,
        queue_name: str = "runs",
        job_path: str = DEFAULT_JOB_PATH,
        resume_job_path: str = DEFAULT_RESUME_JOB_PATH,
        diff_queue_name: str = DIFF_QUEUE_NAME,
        diff_job_path: str = DEFAULT_DIFF_JOB_PATH,
    ) -> None:
        self._redis_url = redis_url
        self._queue_name = queue_name
        self._job_path = job_path
        self._resume_job_path = resume_job_path
        self._diff_queue_name = diff_queue_name
        self._diff_job_path = diff_job_path
        self._connection: Any = None
        self._queue: Any = None
        self._diff_queue: Any = None

    def _connect(self) -> Any:
        if self._queue is None:
            import redis
            from rq import Queue

            self._connection = redis.Redis.from_url(
                self._redis_url, socket_connect_timeout=2, socket_timeout=2
            )
            self._queue = Queue(self._queue_name, connection=self._connection)
        return self._queue

    @property
    def queue(self) -> Any:
        return self._connect()

    @property
    def diff_queue(self) -> Any:
        return self._connect_diff()

    @property
    def connection(self) -> Any:
        self._connect()
        return self._connection

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        try:
            queue = self._connect()
            traceparent = current_traceparent()
            meta = {"traceparent": traceparent} if traceparent else None
            kwargs = {"meta": meta} if meta is not None else {}
            if delay_seconds and delay_seconds > 0:
                queue.enqueue_at(
                    ceil_schedule_time(datetime.now(UTC), delay_seconds),
                    self._job_path,
                    run_id,
                    **kwargs,
                )
            else:
                queue.enqueue(self._job_path, run_id, **kwargs)
        except Exception as exc:  # redis/RQ connection or serialization error
            raise QueueUnavailable(f"queue unavailable: {exc}") from exc

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        """Enqueue a resume job for an approved blocked run (run id + approval id only)."""
        try:
            queue = self._connect()
            traceparent = current_traceparent()
            meta = {"traceparent": traceparent} if traceparent else None
            kwargs = {"meta": meta} if meta is not None else {}
            queue.enqueue(self._resume_job_path, run_id, approval_id, **kwargs)
        except Exception as exc:  # redis/RQ connection or serialization error
            raise QueueUnavailable(f"queue unavailable: {exc}") from exc

    def pending_run_ids(self) -> set[str]:
        """Run ids referenced by jobs waiting in the live queue or scheduled registry.

        Used by reconciliation after a Redis crash/restart: queued runs absent from both
        places need a fresh job. Jobs currently being executed are deliberately not
        included, so a stale zombie job cannot mask a lost retry dispatch.
        """
        try:
            queue = self._connect()
            from rq.job import Job

            job_ids = list(queue.job_ids or [])
            job_ids.extend(queue.scheduled_job_registry.get_job_ids())
            if not job_ids:
                return set()
            run_ids: set[str] = set()
            for job in Job.fetch_many(job_ids, connection=self._connection):
                if job is None:
                    continue
                args = getattr(job, "args", None) or ()
                if args and isinstance(args[0], str):
                    run_ids.add(args[0])
            return run_ids
        except Exception as exc:  # redis/RQ connection or serialization error
            raise QueueUnavailable(f"queue unavailable: {exc}") from exc

    def _connect_diff(self) -> Any:
        if self._diff_queue is None:
            self._connect()
            from rq import Queue

            self._diff_queue = Queue(self._diff_queue_name, connection=self._connection)
        return self._diff_queue

    def enqueue_diff(self, diff_id: str) -> None:
        """Enqueue a diff job on its own queue so diffs do not wait behind long runs."""
        try:
            queue = self._connect_diff()
            traceparent = current_traceparent()
            meta = {"traceparent": traceparent} if traceparent else None
            kwargs: dict[str, Any] = {"job_timeout": DIFF_JOB_TIMEOUT_SECONDS}
            if meta is not None:
                kwargs["meta"] = meta
            queue.enqueue(self._diff_job_path, diff_id, **kwargs)
        except Exception as exc:  # redis/RQ connection or serialization error
            raise QueueUnavailable(f"queue unavailable: {exc}") from exc

    def ping(self) -> bool:
        try:
            self._connect()
            return bool(self._connection.ping())
        except Exception:
            return False
