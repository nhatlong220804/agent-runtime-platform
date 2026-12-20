from __future__ import annotations

import hashlib
import json
import types
from dataclasses import replace

import pytest
from conftest import run_payload
from fastapi.testclient import TestClient

from agent_platform.api.app import create_app
from agent_platform.api.webhooks import sign_webhook
from agent_platform.service.runs import RunService

SECRET = "test-webhook-secret"
OTHER_SECRET = "other-source-secret"


def webhook_payload(**overrides):
    payload = run_payload()
    payload.pop("timeout_seconds", None)
    payload.pop("max_attempts", None)
    payload.update(
        {"timeout_seconds": 30, "max_attempts": 3, "agent_name": "echo", "agent_version": "0.1.0"}
    )
    payload.update(overrides)
    return payload


def encode(payload_or_bytes) -> bytes:
    if isinstance(payload_or_bytes, bytes):
        return payload_or_bytes
    return json.dumps(payload_or_bytes, separators=(",", ":")).encode("utf-8")


def signed_headers(env, raw: bytes, *, secret: str = SECRET, timestamp: str | None = None,
                   delivery_id: str | None = None, signature: str | None = None) -> dict[str, str]:
    ts = str(int(env.clock.now().timestamp())) if timestamp is None else timestamp
    headers = {
        "Content-Type": "application/json",
        "X-Timestamp": ts,
        "X-Signature": sign_webhook(secret, ts, raw) if signature is None else signature,
    }
    if delivery_id is not None:
        headers["X-Delivery-Id"] = delivery_id
    return headers


@pytest.fixture
def wenv(test_settings, clock, repo, queue):
    settings = replace(
        test_settings, webhook_secrets={"github": SECRET, "stripe": OTHER_SECRET}
    )
    app = create_app(settings=settings, repository=repo, queue=queue, clock=clock)
    client = TestClient(app)
    service = RunService(repo, clock, settings)
    return types.SimpleNamespace(
        app=app,
        client=client,
        repo=repo,
        queue=queue,
        clock=clock,
        settings=settings,
        service=service,
    )


def post_webhook(env, *, source: str = "github", body=None, headers: dict[str, str] | None = None):
    raw = encode(webhook_payload() if body is None else body)
    return env.client.post(
        f"/webhooks/{source}",
        content=raw,
        headers=signed_headers(env, raw) if headers is None else headers,
    ), raw


def test_valid_webhook_creates_one_webhook_run_and_enqueues(wenv):
    resp, raw = post_webhook(wenv)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["trigger_type"] == "webhook"
    assert body["trigger_key"] == hashlib.sha256(b"webhook|github|" + raw).hexdigest()
    assert body["schedule_id"] is None
    assert body["status"] == "queued" and body["attempt"] == 0
    assert wenv.queue.enqueued == [(body["id"], 0.0)]
    events = wenv.client.get(f"/runs/{body['id']}/events").json()
    assert [e["type"] for e in events["items"]] == ["run.created", "run.queued"]


def test_identical_webhook_body_without_delivery_id_replays_200(wenv):
    payload = webhook_payload()
    first, _ = post_webhook(wenv, body=payload)
    second, _ = post_webhook(wenv, body=payload)
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert len(wenv.queue.enqueued) == 1
    assert wenv.client.get("/runs").json()["count"] == 1


def test_delivery_id_dedupes_replay_and_conflicts_on_different_body(wenv):
    headers = signed_headers(wenv, encode(webhook_payload()), delivery_id="delivery-0001")
    first = wenv.client.post(
        "/webhooks/github", content=encode(webhook_payload()), headers=headers
    )
    assert first.status_code == 201, first.text
    assert first.json()["trigger_key"] == "delivery-0001"

    replay = wenv.client.post(
        "/webhooks/github", content=encode(webhook_payload()), headers=headers
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]

    changed = encode(webhook_payload(input={"message": "other"}))
    changed_headers = signed_headers(wenv, changed, delivery_id="delivery-0001")
    conflict = wenv.client.post("/webhooks/github", content=changed, headers=changed_headers)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"
    assert len(wenv.queue.enqueued) == 1
    assert wenv.client.get("/runs").json()["count"] == 1


def test_unknown_webhook_source_returns_404_without_creating_a_run(wenv):
    resp, _ = post_webhook(wenv, source="unknown-source")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "webhook_source_not_found"
    assert wenv.client.get("/runs").json()["count"] == 0
    assert wenv.queue.enqueued == []

    # Unknown source is rejected before any signature check (no auth oracle).
    raw = encode(webhook_payload())
    bare = wenv.client.post("/webhooks/unknown-source", content=raw)
    assert bare.status_code == 404


def test_bad_or_missing_webhook_signature_returns_401(wenv):
    raw = encode(webhook_payload())

    wrong_secret = wenv.client.post(
        "/webhooks/github", content=raw, headers=signed_headers(wenv, raw, secret="wrong")
    )
    assert wrong_secret.status_code == 401
    assert wrong_secret.json()["error"]["code"] == "webhook_signature_invalid"

    tampered = wenv.client.post(
        "/webhooks/github",
        content=raw + b" ",
        headers=signed_headers(wenv, raw),
    )
    assert tampered.status_code == 401

    no_signature_headers = signed_headers(wenv, raw)
    no_signature_headers.pop("X-Signature")
    missing = wenv.client.post("/webhooks/github", content=raw, headers=no_signature_headers)
    assert missing.status_code == 401
    assert wenv.client.get("/runs").json()["count"] == 0
    assert wenv.queue.enqueued == []


def test_webhook_timestamp_skew_returns_401_and_boundary_is_accepted(wenv):
    raw = encode(webhook_payload())
    now = int(wenv.clock.now().timestamp())

    for offset in (-301, 301):
        ts = str(now + offset)
        resp = wenv.client.post(
            "/webhooks/github",
            content=raw,
            headers=signed_headers(wenv, raw, timestamp=ts),
        )
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "webhook_timestamp_skew"

    invalid_ts = wenv.client.post(
        "/webhooks/github",
        content=raw,
        headers=signed_headers(wenv, raw, timestamp="not-a-number"),
    )
    assert invalid_ts.status_code == 401
    assert invalid_ts.json()["error"]["code"] == "webhook_timestamp_skew"
    assert wenv.client.get("/runs").json()["count"] == 0

    ts_ok = str(now - 300)
    accepted = wenv.client.post(
        "/webhooks/github",
        content=raw,
        headers=signed_headers(wenv, raw, timestamp=ts_ok),
    )
    assert accepted.status_code == 201


def test_signed_invalid_webhook_body_and_bad_delivery_id_return_422(wenv):
    for raw in (b"not-json", b"[]", encode({"agent_name": "echo"})):
        headers = signed_headers(wenv, raw)
        resp = wenv.client.post("/webhooks/github", content=raw, headers=headers)
        assert resp.status_code == 422, (raw, resp.status_code, resp.text)
        assert resp.json()["error"]["code"] == "invalid_request"

    raw = encode(webhook_payload())
    too_long = signed_headers(wenv, raw, delivery_id="x" * 129)
    resp = wenv.client.post("/webhooks/github", content=raw, headers=too_long)
    assert resp.status_code == 422
    assert wenv.client.get("/runs").json()["count"] == 0


def test_queue_failure_after_webhook_commit_keeps_run_durable(wenv):
    raw = encode(webhook_payload())
    wenv.queue.fail_next = True
    resp = wenv.client.post(
        "/webhooks/github",
        content=raw,
        headers=signed_headers(wenv, raw, delivery_id="delivery-queue-1"),
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "queue_unavailable"
    assert wenv.client.get("/runs").json()["count"] == 1
    assert wenv.queue.enqueued == []

    replay = wenv.client.post(
        "/webhooks/github",
        content=raw,
        headers=signed_headers(wenv, raw, delivery_id="delivery-queue-1"),
    )
    assert replay.status_code == 200
    assert wenv.client.get("/runs").json()["count"] == 1
