from __future__ import annotations

import uuid

from conftest import run_payload

from agent_platform.domain.status import RunStatus
from agent_platform.worker.worker import Worker


def post_run(env, payload=None, key="key-abcdef12"):
    headers = {} if key is None else {"Idempotency-Key": key}
    return env.client.post("/runs", json=payload or run_payload(), headers=headers)


def test_create_run_returns_201_queued_and_enqueues_once(env):
    resp = post_run(env)
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "queued"
    assert body["agent_name"] == "echo"
    assert body["trigger_type"] == "api"
    assert body["trigger_key"] is None and body["schedule_id"] is None
    assert body["attempt"] == 0 and body["max_attempts"] == 3
    assert body["request_hash" if False else "id"]
    assert env.queue.enqueued == [(body["id"], 0.0)]
    # response must not leak internal idempotency material
    assert "idempotency_key" not in body and "request_hash" not in body


def test_idempotent_replay_returns_200_same_id_and_does_not_reenqueue(env):
    first = post_run(env, key="key-abcdef12")
    second = post_run(env, key="key-abcdef12")
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert len(env.queue.enqueued) == 1
    count = env.client.get("/runs").json()["count"]
    assert count == 1


def test_conflicting_body_with_same_key_returns_409(env):
    post_run(env, key="key-abcdef12")
    conflict = post_run(env, payload=run_payload(input={"message": "other"}), key="key-abcdef12")
    assert conflict.status_code == 409
    body = conflict.json()
    assert body["error"]["code"] == "idempotency_conflict"
    assert env.client.get("/runs").json()["count"] == 1


def test_missing_or_short_idempotency_key_is_422(env):
    assert post_run(env, key=None).status_code == 422
    too_short = post_run(env, key="short")
    assert too_short.status_code == 422
    assert too_short.json()["error"]["code"] == "invalid_request"


def test_request_validation_errors_return_422(env):
    bad_cases = [
        run_payload(input={"message": ""}),
        run_payload(input={"message": "x" * 2001}),
        run_payload(input={"message": "hi", "work_seconds": 31}),
        run_payload(input={"message": "hi", "unknown": 1}),
        run_payload(timeout_seconds=0),
        run_payload(timeout_seconds=3601),
        run_payload(max_attempts=0),
        run_payload(max_attempts=11),
        run_payload(agent_name=""),
        run_payload(agent_version="v" * 65),
    ]
    for payload in bad_cases:
        resp = env.client.post(
            "/runs", json=payload, headers={"Idempotency-Key": "key-abcdef12"}
        )
        assert resp.status_code == 422, (payload, resp.status_code, resp.text)


def test_queue_failure_after_commit_returns_503_but_run_is_durable(env):
    env.queue.fail_next = True
    resp = post_run(env, key="key-queuefail")
    assert resp.status_code == 503
    body = resp.json()
    assert body["error"]["code"] == "queue_unavailable"

    # run was persisted as queued (not lost, not claimed)
    listing = env.client.get("/runs").json()
    assert listing["count"] == 1
    run = listing["items"][0]
    assert run["status"] == "queued"
    assert env.queue.enqueued == []


def test_get_run_and_unknown_ids(env):
    run_id = post_run(env).json()["id"]
    assert env.client.get(f"/runs/{run_id}").status_code == 200
    missing = env.client.get(f"/runs/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "run_not_found"
    assert env.client.get("/runs/not-a-uuid").status_code == 404


def test_list_runs_filters_and_pagination(env):
    for i in range(4):
        post_run(env, key=f"key-{i:08d}")
    other = post_run(
        env, payload=run_payload(agent_name="other-agent"), key="key-other-01"
    ).json()["id"]
    listing = env.client.get("/runs").json()
    assert listing["count"] == 5 and listing["limit"] == 20 and listing["offset"] == 0
    page = env.client.get("/runs?limit=2&offset=1").json()
    assert page["count"] == 5 and len(page["items"]) == 2 and page["limit"] == 2
    echo = env.client.get("/runs?agent_name=echo").json()
    assert echo["count"] == 4
    assert other not in [i["id"] for i in echo["items"]]
    assert all(i["agent_name"] == "echo" for i in echo["items"])
    # repeated items across pages must not overlap
    p1 = env.client.get("/runs?limit=2&offset=0").json()["items"]
    p2 = env.client.get("/runs?limit=2&offset=2").json()["items"]
    assert not ({i["id"] for i in p1} & {i["id"] for i in p2})

    assert env.client.get("/runs?status=succeeded").json()["count"] == 0
    assert env.client.get("/runs?limit=0").status_code == 422
    assert env.client.get("/runs?limit=101").status_code == 422
    assert env.client.get("/runs?status=bogus").status_code == 422
    assert env.client.get("/runs?offset=-1").status_code == 422
    assert env.client.get("/runs?trigger_type=bogus").status_code == 422
    assert env.client.get("/runs?trigger_type=api").json()["count"] == 5


def test_list_runs_trigger_type_filter(env):
    env.client.post("/runs", json=run_payload(), headers={"Idempotency-Key": "key-abcdef12"})
    for i, trigger in enumerate(("cron", "webhook", "diff")):
        env.service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "hello"},
            timeout_seconds=30,
            max_attempts=3,
            idempotency_key=f"key-trig-{i:04d}",
            trigger_type=trigger,
            trigger_key=f"{trigger}|fixture|{i}",
        )
    for trigger in ("api", "cron", "webhook", "diff"):
        listing = env.client.get(f"/runs?trigger_type={trigger}").json()
        assert listing["count"] == 1, trigger
        assert [i["trigger_type"] for i in listing["items"]] == [trigger]
    combined = env.client.get("/runs?agent_name=echo&trigger_type=diff").json()
    assert combined["count"] == 1
    assert env.client.get("/runs?agent_name=other&trigger_type=diff").json()["count"] == 0


def test_events_listing_ordered_and_paginated(env):
    run_id = post_run(env).json()["id"]
    events = env.client.get(f"/runs/{run_id}/events").json()
    assert events["count"] == 2
    assert [e["seq"] for e in events["items"]] == [1, 2]
    assert [e["type"] for e in events["items"]] == ["run.created", "run.queued"]
    page = env.client.get(f"/runs/{run_id}/events?limit=1&offset=1").json()
    assert page["count"] == 2 and len(page["items"]) == 1 and page["items"][0]["seq"] == 2
    assert env.client.get(f"/runs/{uuid.uuid4()}/events").status_code == 404
    assert env.client.get(f"/runs/{run_id}/events?limit=101").status_code == 422


def test_cancel_queued_run_via_api(env):
    run_id = post_run(env).json()["id"]
    resp = env.client.post(f"/runs/{run_id}/cancel")
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    again = env.client.post(f"/runs/{run_id}/cancel")
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "invalid_transition"
    assert again.json()["error"]["details"] == {"from": "cancelled", "to": "cancelled"}
    assert env.client.post(f"/runs/{uuid.uuid4()}/cancel").status_code == 404


def test_cancel_running_run_sets_flag_then_worker_finishes(env):
    run_id = post_run(env).json()["id"]
    claimed = env.service.claim(run_id)
    assert claimed is not None
    resp = env.client.post(f"/runs/{run_id}/cancel")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "running" and body["cancel_requested"] is True
    second = env.client.post(f"/runs/{run_id}/cancel")
    assert second.status_code == 200 and second.json()["cancel_requested"] is True
    # after worker completes cancellation, cancel is an invalid transition
    assert env.service.finish_cancelled(claimed) is True
    final = env.client.post(f"/runs/{run_id}/cancel")
    assert final.status_code == 409


def test_worker_run_is_visible_through_api(env):
    run_id = post_run(env, payload=run_payload(input={"message": "hello"})).json()["id"]
    worker = Worker(env.repo, env.clock, env.settings)
    assert worker.process_run(run_id).outcome == "succeeded"
    body = env.client.get(f"/runs/{run_id}").json()
    assert body["status"] == "succeeded"
    assert body["attempt"] == 1
    assert body["output"] == {"message": "hello", "echo": True, "work_seconds": 0.0}
    events = env.client.get(f"/runs/{run_id}/events").json()["items"]
    assert [e["type"] for e in events] == [
        "run.created",
        "run.queued",
        "run.started",
        "run.succeeded",
    ]
    assert events[-1]["to_status"] == "succeeded"


def test_health_live_and_ready(env):
    live = env.client.get("/health/live")
    assert live.status_code == 200 and live.json() == {"status": "ok"}
    ready = env.client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"database": "ok", "queue": "ok"}

    env.repo.healthy = False
    degraded = env.client.get("/health/ready")
    assert degraded.status_code == 503
    assert degraded.json()["status"] == "degraded"
    assert degraded.json()["checks"]["database"] == "error"
    env.repo.healthy = True

    env.queue.healthy = False
    degraded2 = env.client.get("/health/ready")
    assert degraded2.status_code == 503
    assert degraded2.json()["checks"]["queue"] == "error"
    # live stays ok when dependencies are down
    assert env.client.get("/health/live").status_code == 200


def test_status_enum_serialises_as_string(env):
    run_id = post_run(env).json()["id"]
    body = env.client.get(f"/runs/{run_id}").json()
    assert body["status"] == str(RunStatus.QUEUED)
    assert isinstance(body["status"], str)


def test_sandbox_input_is_accepted_by_schema(env):
    payload = run_payload(
        agent_name="sandbox",
        input={
            "image": "python:3.12-slim",
            "command": ["python", "-c", "print('hi')"],
            "workspace_in": "manifests/seed/1.json",
        },
    )
    resp = post_run(env, payload=payload, key="key-sandbox-0001")
    assert resp.status_code == 201
    body = resp.json()
    assert body["agent_name"] == "sandbox"
    assert body["input"]["image"] == "python:3.12-slim"
    assert body["input"]["workspace_in"] == "manifests/seed/1.json"


def test_invalid_sandbox_input_returns_422(env):
    payload = run_payload(
        agent_name="sandbox",
        input={"image": "python:3.12-slim", "command": []},
    )
    resp = post_run(env, payload=payload, key="key-sandbox-0002")
    assert resp.status_code == 422
