"""Cursor event pagination helpers and SSE stream (M3-T06).

The SSE stream is a presentation view over persisted `run_events`: it replays events with
`seq > Last-Event-ID` in ascending order, polls the database every `SSE_POLL_MS` (default
300 ms), emits `: ping` heartbeats every `SSE_HEARTBEAT_SECONDS` (default 15 s), and closes after
a terminal event or when the run is already terminal and no events remain. History remains the
authoritative source of truth for disconnected clients.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from fastapi import APIRouter, Header
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from ..config import Settings
from ..domain.errors import InvalidRequest
from ..domain.models import (
    EV_CANCELLED,
    EV_FAILED,
    EV_SUCCEEDED,
    EV_TIMED_OUT,
    RunEvent,
)
from ..domain.status import is_terminal
from ..service.runs import RunService
from .schemas import to_event_out

TERMINAL_EVENT_TYPES = frozenset({EV_SUCCEEDED, EV_FAILED, EV_TIMED_OUT, EV_CANCELLED})


def parse_last_event_id(raw: str | None) -> int:
    if raw is None or raw.strip() == "":
        return 0
    try:
        value = int(raw.strip())
    except (TypeError, ValueError) as exc:
        raise InvalidRequest("Last-Event-ID must be a non-negative integer") from exc
    if value < 0:
        raise InvalidRequest("Last-Event-ID must be a non-negative integer")
    return value


def format_sse_event(event: RunEvent) -> str:
    seq = int(event.seq or 0)
    data = to_event_out(event).model_dump_json()
    return f"id: {seq}\ndata: {data}\n\n"


def _fetch_events(
    service: RunService, run_id: str, cursor: int, limit: int
) -> list[RunEvent]:
    items, _, _, _ = service.list_events(run_id, limit=limit, after_seq=cursor)
    return items


async def stream_run_events(
    *,
    service: RunService,
    run_id: str,
    after_seq: int = 0,
    poll_seconds: float = 0.3,
    heartbeat_seconds: float = 15.0,
    sleep: Callable[[float], Any] | None = None,
    monotonic: Callable[[], float] | None = None,
) -> AsyncIterator[str]:
    sleep_fn = sleep or asyncio.sleep
    monotonic_fn = monotonic or time.monotonic
    cursor = after_seq
    last_sent = monotonic_fn()
    page_size = max(1, int(service.settings.api_max_page_size))
    terminal_status_seen = False

    while True:
        while True:
            events = await run_in_threadpool(
                _fetch_events, service, run_id, cursor, page_size
            )
            if not events:
                break
            for event in events:
                yield format_sse_event(event)
                cursor = int(event.seq or 0)
                last_sent = monotonic_fn()
                if event.type in TERMINAL_EVENT_TYPES:
                    return
            if len(events) < page_size:
                break

        run = await run_in_threadpool(service.get_run, run_id)
        if is_terminal(run.status):
            # The worker may have committed the terminal status after the fetch above; loop
            # once more to drain any persisted events (the terminal event) before closing.
            if terminal_status_seen:
                return
            terminal_status_seen = True
            continue
        now = monotonic_fn()
        if now - last_sent >= heartbeat_seconds:
            yield ": ping\n\n"
            last_sent = now
        await sleep_fn(poll_seconds)


def build_events_router(*, service: RunService, settings: Settings) -> APIRouter:
    router = APIRouter()

    @router.get("/runs/{run_id}/events/stream")
    async def stream_events(
        run_id: str,
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> StreamingResponse:
        await run_in_threadpool(service.get_run, run_id)
        after_seq = parse_last_event_id(last_event_id)
        poll_seconds = max(settings.sse_poll_ms, 1) / 1000.0
        generator = stream_run_events(
            service=service,
            run_id=run_id,
            after_seq=after_seq,
            poll_seconds=poll_seconds,
            heartbeat_seconds=settings.sse_heartbeat_seconds,
        )
        return StreamingResponse(
            generator,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router
