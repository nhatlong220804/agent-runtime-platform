from __future__ import annotations

import hashlib

from conftest import run_payload


def post_run(env, *, trigger_type: str | None = None, payload=None, key="key-chat-0001"):
    url = "/runs" if trigger_type is None else f"/runs?trigger_type={trigger_type}"
    headers = {} if key is None else {"Idempotency-Key": key}
    return env.client.post(url, json=payload or run_payload(), headers=headers)


def test_chat_trigger_creates_chat_run_with_hashed_trigger_key(env):
    resp = post_run(env, trigger_type="chat", key="key-chat-0001")
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["trigger_type"] == "chat"
    expected = hashlib.sha256(b"chat|echo|key-chat-0001").hexdigest()
    assert body["trigger_key"] == expected
    assert body["schedule_id"] is None
    assert body["status"] == "queued"
    assert "idempotency_key" not in body
    assert "key-chat-0001" not in body["trigger_key"]
    assert env.queue.enqueued == [(body["id"], 0.0)]


def test_chat_trigger_replay_conflict_and_agent_scope(env):
    first = post_run(env, trigger_type="chat", key="key-chat-0001")
    replay = post_run(env, trigger_type="chat", key="key-chat-0001")
    assert first.status_code == 201 and replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]
    assert len(env.queue.enqueued) == 1

    conflict = post_run(
        env,
        trigger_type="chat",
        key="key-chat-0001",
        payload=run_payload(input={"message": "different"}),
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"

    # API idempotency scope is per agent: the same key for another agent is a separate chat run.
    other = post_run(
        env,
        trigger_type="chat",
        key="key-chat-0001",
        payload=run_payload(agent_name="other-agent"),
    )
    assert other.status_code == 201, other.text
    other_body = other.json()
    assert other_body["trigger_type"] == "chat"
    assert other_body["id"] != first.json()["id"]
    assert other_body["trigger_key"] == hashlib.sha256(
        b"chat|other-agent|key-chat-0001"
    ).hexdigest()
    assert env.client.get("/runs").json()["count"] == 2


def test_post_runs_rejects_unsupported_trigger_types(env):
    for trigger_type in ("cron", "webhook", "bogus"):
        resp = post_run(env, trigger_type=trigger_type, key="key-chat-bad1")
        assert resp.status_code == 422, (trigger_type, resp.status_code, resp.text)
        assert resp.json()["error"]["code"] == "invalid_request"
    assert env.client.get("/runs").json()["count"] == 0
    assert env.queue.enqueued == []
