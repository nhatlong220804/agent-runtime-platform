"""RQ job entry point: processes one run id and re-enqueues it after a retry backoff."""

from __future__ import annotations

from ..config import Settings
from ..db.repository import SqlRepository, make_engine, make_session_factory
from ..domain.clock import SystemClock
from ..mcp.adapters.stdio import StdioMcpAdapter
from ..mcp.gateway import (
    DEFAULT_TOOL_TIMEOUT_SECONDS,
    DEFAULT_TOOL_TIMEOUTS,
    ToolGateway,
)
from ..observability.tracing import Tracing, tracing_from_settings
from ..service.queue import RQQueue
from .tool_runner import ToolCallingRunner
from .worker import Worker

QUEUE_NAME = "runs"
_PROCESS_TRACING: Tracing | None = None


def current_job_traceparent() -> str | None:
    from rq import get_current_job

    job = get_current_job()
    if job is None:
        return None
    meta = getattr(job, "meta", None) or {}
    value = meta.get("traceparent")
    return value if isinstance(value, str) and value else None


def _process_tracing(settings: Settings) -> Tracing:
    global _PROCESS_TRACING
    if _PROCESS_TRACING is None:
        _PROCESS_TRACING = tracing_from_settings(settings)
    return _PROCESS_TRACING


def process_run_job(run_id: str) -> str:
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    try:
        repository = SqlRepository(make_session_factory(engine))
        queue = RQQueue(settings.redis_url, queue_name=QUEUE_NAME)
        worker = Worker(
            repository,
            SystemClock(),
            settings,
            tracing=_process_tracing(settings),
        )
        outcome = worker.process_run(run_id, traceparent=current_job_traceparent())
        if outcome.outcome == "retry_scheduled" and outcome.retry_delay is not None:
            queue.enqueue(run_id, delay_seconds=outcome.retry_delay)
        return outcome.outcome
    finally:
        engine.dispose()


def process_resume_job(run_id: str, approval_id: str | None = None) -> str:
    """Resume a blocked run after approval with the same attempt token and step cursor."""
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    try:
        repository = SqlRepository(make_session_factory(engine))
        clock = SystemClock()
        queue = RQQueue(settings.redis_url, queue_name=QUEUE_NAME)
        gateway = ToolGateway(
            repository,
            StdioMcpAdapter(),
            clock=clock,
            approval_ttl_seconds=settings.approval_ttl_seconds,
            default_timeout_seconds=DEFAULT_TOOL_TIMEOUT_SECONDS,
            tool_timeouts=DEFAULT_TOOL_TIMEOUTS,
            max_calls_per_tool_per_run=settings.tool_max_calls_per_run,
        )
        worker = Worker(
            repository,
            clock,
            settings,
            runner=ToolCallingRunner(gateway),
            tracing=_process_tracing(settings),
        )
        outcome = worker.resume_run(
            run_id,
            approval_id=approval_id,
            traceparent=current_job_traceparent(),
        )
        if outcome.outcome == "retry_scheduled" and outcome.retry_delay is not None:
            queue.enqueue(run_id, delay_seconds=outcome.retry_delay)
        return outcome.outcome
    finally:
        engine.dispose()
