from __future__ import annotations

import json
import uuid

from conftest import run_payload

from agent_platform.worker.worker import Worker


def completed_run(env, key="key-events-0001"):
    resp = env.client.post(
        "/runs",
        json=run_payload(),
        headers={"Idempotency-Key": key},
    )
    assert resp.status_code == 201, resp.text
    run_id = resp.json()["id"]
    worker = Worker(env.repo, env.clock, env.settings)
    assert worker.process_run(run_id).outcome == "succeeded"
    return run_id


def parse_sse(text: str):
    events = []
    pings = []
    for block in text.split("\n\n"):
        if not block:
            continue
        if block == ": ping":
            pings.append(block)
            continue
        lines = block.split("\n")
        assert len(lines) == 2, lines
        assert lines[0].startswith("id: ") and lines[1].startswith("data: ")
        events.append(
            (int(lines[0].removeprefix("id: ")), json.loads(lines[1].removeprefix("data: ")))
        )
    return events, pings


def test_event_history_cursor_pagination_after_seq(env):
    run_id = completed_run(env)
    history = env.client.get(f"/runs/{run_id}/events").json()
    assert history["count"] == 4 and history["after_seq"] is None
    assert [e["seq"] for e in history["items"]] == [1, 2, 3, 4]

    page1 = env.client.get(f"/runs/{run_id}/events?after_seq=1&limit=2")
    assert page1.status_code == 200, page1.text
    body1 = page1.json()
    assert [e["seq"] for e in body1["items"]] == [2, 3]
    assert body1["after_seq"] == 1 and body1["limit"] == 2 and body1["offset"] == 0
    assert body1["count"] == 3

    page2 = env.client.get(f"/runs/{run_id}/events?after_seq=3&limit=2").json()
    assert [e["seq"] for e in page2["items"]] == [4]
    assert page2["count"] == 1 and page2["after_seq"] == 3
    combined = [e["seq"] for e in body1["items"]] + [e["seq"] for e in page2["items"]]
    assert combined == [2, 3, 4]  # no skips, no duplicates, ascending

    start = env.client.get(f"/runs/{run_id}/events?after_seq=0").json()
    assert [e["seq"] for e in start["items"]] == [1, 2, 3, 4] and start["count"] == 4
    end = env.client.get(f"/runs/{run_id}/events?after_seq=4").json()
    assert end["items"] == [] and end["count"] == 0
    beyond = env.client.get(f"/runs/{run_id}/events?after_seq=99").json()
    assert beyond["items"] == [] and beyond["count"] == 0

    assert env.client.get(f"/runs/{run_id}/events?after_seq=-1").status_code == 422
    mixed = env.client.get(f"/runs/{run_id}/events?after_seq=1&offset=1")
    assert mixed.status_code == 422
    assert mixed.json()["error"]["code"] == "invalid_request"
    assert env.client.get(f"/runs/{uuid.uuid4()}/events?after_seq=1").status_code == 404


def test_sse_stream_replays_ordered_events_and_closes_on_terminal(env):
    run_id = completed_run(env)
    history = env.client.get(f"/runs/{run_id}/events").json()["items"]

    resp = env.client.get(f"/runs/{run_id}/events/stream")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events, pings = parse_sse(resp.text)
    assert pings == []
    assert [seq for seq, _ in events] == [1, 2, 3, 4]
    assert [data["type"] for _, data in events] == [
        "run.created",
        "run.queued",
        "run.started",
        "run.succeeded",
    ]
    assert [data for _, data in events] == history
    assert resp.text.endswith("\n\n")


def test_sse_reconnect_with_last_event_id_has_no_skips_or_duplicates(env):
    run_id = completed_run(env)

    full_resp = env.client.get(f"/runs/{run_id}/events/stream")
    full_events, _ = parse_sse(full_resp.text)
    assert [seq for seq, _ in full_events] == [1, 2, 3, 4]

    resumed_resp = env.client.get(
        f"/runs/{run_id}/events/stream", headers={"Last-Event-ID": "2"}
    )
    assert resumed_resp.status_code == 200
    resumed_events, _ = parse_sse(resumed_resp.text)
    assert [seq for seq, _ in resumed_events] == [3, 4]

    # Simulated dropped connection after seq 2, then reconnect from Last-Event-ID 2.
    combined_ids = [seq for seq, _ in full_events[:2]] + [
        seq for seq, _ in resumed_events
    ]
    assert combined_ids == [1, 2, 3, 4]
    assert len(combined_ids) == len(set(combined_ids))

    up_to_date = env.client.get(
        f"/runs/{run_id}/events/stream", headers={"Last-Event-ID": "4"}
    )
    assert up_to_date.status_code == 200
    assert up_to_date.text == ""

    from_start = env.client.get(
        f"/runs/{run_id}/events/stream", headers={"Last-Event-ID": "0"}
    )
    start_events, _ = parse_sse(from_start.text)
    assert [seq for seq, _ in start_events] == [1, 2, 3, 4]


def test_sse_stream_errors_for_unknown_run_and_invalid_last_event_id(env):
    missing = env.client.get(f"/runs/{uuid.uuid4()}/events/stream")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "run_not_found"

    run_id = completed_run(env)
    for bad in ("abc", "-1", "1.5"):
        resp = env.client.get(
            f"/runs/{run_id}/events/stream", headers={"Last-Event-ID": bad}
        )
        assert resp.status_code == 422, (bad, resp.status_code, resp.text)
        assert resp.json()["error"]["code"] == "invalid_request"
