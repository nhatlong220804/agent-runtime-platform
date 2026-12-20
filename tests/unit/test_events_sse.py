from __future__ import annotations

import asyncio
import json

import pytest

from agent_platform.api.events import (
    format_sse_event,
    parse_last_event_id,
    stream_run_events,
)
from agent_platform.domain.errors import InvalidRequest

BASE = dict(
    agent_name="echo",
    agent_version="0.1.0",
    input={"message": "hello"},
    idempotency_key="key-sse-0001",
)


async def collect(stream) -> list[str]:
    return [chunk async for chunk in stream]


def sse_ids(chunks: list[str]) -> list[int]:
    ids = []
    for chunk in chunks:
        if chunk.startswith("id: "):
            ids.append(int(chunk.splitlines()[0].removeprefix("id: ")))
    return ids


def test_sse_event_format_is_id_plus_history_json():
    from agent_platform.api.schemas import to_event_out
    from agent_platform.domain.clock import FakeClock
    from agent_platform.domain.models import new_run

    clock = FakeClock()
    run, events = new_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hello"},
        timeout_seconds=30,
        max_attempts=3,
        idempotency_key="key-sse-0001",
        now=clock.now(),
    )
    event = events[0]
    event = type(event)(
        id=event.id,
        run_id=event.run_id,
        seq=1,
        type=event.type,
        from_status=event.from_status,
        to_status=event.to_status,
        attempt=event.attempt,
        code=event.code,
        message=event.message,
        details=event.details,
        created_at=event.created_at,
    )
    frame = format_sse_event(event)
    assert frame.endswith("\n\n")
    lines = frame[:-2].split("\n")
    assert len(lines) == 2
    assert lines[0] == "id: 1"
    assert lines[1].startswith("data: ")
    payload = json.loads(lines[1].removeprefix("data: "))
    assert payload == json.loads(to_event_out(event).model_dump_json())
    assert payload["seq"] == 1 and payload["type"] == "run.created"


@pytest.mark.parametrize("raw,expected", [(None, 0), ("", 0), ("0", 0), ("7", 7), (" 12 ", 12)])
def test_parse_last_event_id_accepts_cursor_values(raw, expected):
    assert parse_last_event_id(raw) == expected


@pytest.mark.parametrize("raw", ["-1", "abc", "1.5", "1,2"])
def test_parse_last_event_id_rejects_invalid_values(raw):
    with pytest.raises(InvalidRequest) as exc:
        parse_last_event_id(raw)
    assert exc.value.http_status == 422


def test_stream_replays_ordered_events_then_closes_without_polling(env):
    run = env.service.create_run(**BASE).run
    claimed = env.service.claim(run.id)
    assert claimed is not None
    assert env.service.complete_success(claimed, {"ok": True}) is True

    async def never_sleep(delay):
        raise AssertionError("terminal stream must close without polling")

    full = asyncio.run(
        collect(
            stream_run_events(
                service=env.service,
                run_id=run.id,
                after_seq=0,
                sleep=never_sleep,
                monotonic=lambda: 0.0,
            )
        )
    )
    assert sse_ids(full) == [1, 2, 3, 4]

    resumed = asyncio.run(
        collect(
            stream_run_events(
                service=env.service,
                run_id=run.id,
                after_seq=2,
                sleep=never_sleep,
                monotonic=lambda: 0.0,
            )
        )
    )
    assert sse_ids(resumed) == [3, 4]

    up_to_date = asyncio.run(
        collect(
            stream_run_events(
                service=env.service,
                run_id=run.id,
                after_seq=4,
                sleep=never_sleep,
                monotonic=lambda: 0.0,
            )
        )
    )
    assert up_to_date == []


def test_stream_drains_terminal_event_when_run_becomes_terminal_between_fetch_and_check():
    import types
    from dataclasses import replace

    from agent_platform.domain.clock import FakeClock
    from agent_platform.domain.models import new_event
    from agent_platform.domain.status import RunStatus

    clock = FakeClock()

    def event(seq, event_type, to_status):
        created = new_event(
            run_id="run-race",
            event_type=event_type,
            created_at=clock.now(),
            to_status=to_status,
        )
        return replace(created, seq=seq)

    class RaceService:
        def __init__(self) -> None:
            self.settings = types.SimpleNamespace(api_max_page_size=100)
            self.pages = [
                [
                    event(1, "run.created", RunStatus.QUEUED),
                    event(2, "run.queued", RunStatus.QUEUED),
                    event(3, "run.started", RunStatus.RUNNING),
                ],
                [event(4, "run.succeeded", RunStatus.SUCCEEDED)],
            ]
            self.list_calls = 0

        def list_events(self, run_id, *, limit=None, offset=0, after_seq=None):
            page = self.pages[0] if self.list_calls == 0 else self.pages[1]
            self.list_calls += 1
            return page, len(page), limit, offset

        def get_run(self, run_id):
            # The worker committed the terminal state after the first page was fetched.
            return types.SimpleNamespace(status=RunStatus.SUCCEEDED)

    async def never_sleep(delay):
        raise AssertionError("draining the terminal event must not sleep")

    chunks = asyncio.run(
        collect(
            stream_run_events(
                service=RaceService(),  # type: ignore[arg-type]
                run_id="run-race",
                after_seq=0,
                sleep=never_sleep,
                monotonic=lambda: 0.0,
            )
        )
    )
    assert sse_ids(chunks) == [1, 2, 3, 4]
    assert chunks[-1].startswith("id: 4")


def test_stream_live_follow_polls_emits_heartbeat_and_closes_on_terminal(env):
    run = env.service.create_run(**BASE).run
    state = {"t": 0.0, "sleeps": 0, "claimed": None}

    def monotonic() -> float:
        return state["t"]

    async def fake_sleep(delay: float) -> None:
        state["sleeps"] += 1
        state["t"] += delay
        if state["sleeps"] == 1:
            state["claimed"] = env.service.claim(run.id)
        elif state["sleeps"] == 4:
            assert state["claimed"] is not None
            env.service.complete_success(state["claimed"], {"ok": True})

    chunks = asyncio.run(
        collect(
            stream_run_events(
                service=env.service,
                run_id=run.id,
                after_seq=0,
                poll_seconds=0.3,
                heartbeat_seconds=0.5,
                sleep=fake_sleep,
                monotonic=monotonic,
            )
        )
    )
    assert sse_ids(chunks) == [1, 2, 3, 4]
    assert ": ping\n\n" in chunks
    ping_index = chunks.index(": ping\n\n")
    id3_index = next(
        i for i, chunk in enumerate(chunks) if chunk.startswith("id: 3")
    )
    id4_index = next(
        i for i, chunk in enumerate(chunks) if chunk.startswith("id: 4")
    )
    assert id3_index < ping_index < id4_index
    assert state["sleeps"] == 4
