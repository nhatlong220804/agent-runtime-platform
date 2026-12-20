"""Signed webhook trigger integration tests against a real PostgreSQL 16 database."""

from __future__ import annotations

import json
import os
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.api.app import create_app
from agent_platform.api.webhooks import sign_webhook
from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.service.runs import RunService

pytestmark = pytest.mark.integration

SECRET = "integration-webhook-secret"


class RecordingQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, float]] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append((run_id, delay_seconds))

    def ping(self) -> bool:
        return True


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


@pytest.fixture
def engine(database_url):
    eng = create_engine(database_url, pool_pre_ping=True, future=True)
    with eng.begin() as conn:
        conn.execute(
            text("TRUNCATE TABLE run_events, runs, schedules RESTART IDENTITY CASCADE")
        )
    yield eng
    eng.dispose()


@pytest.fixture
def repo(engine):
    return SqlRepository(sessionmaker(bind=engine, expire_on_commit=False, future=True))


@pytest.fixture
def env(engine, repo):
    settings = Settings(webhook_secrets={"github": SECRET})
    clock = FakeClock()
    queue = RecordingQueue()
    app = create_app(settings=settings, repository=repo, queue=queue, clock=clock)
    return {
        "client": TestClient(app),
        "repo": repo,
        "queue": queue,
        "clock": clock,
        "service": RunService(repo, clock, settings),
    }


def _payload(**overrides):
    payload = {
        "agent_name": "echo",
        "agent_version": "0.1.0",
        "input": {"message": "hi"},
        "timeout_seconds": 30,
        "max_attempts": 3,
    }
    payload.update(overrides)
    return payload


def _raw(payload) -> bytes:
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def _headers(clock, raw: bytes, *, delivery_id: str | None = None) -> dict[str, str]:
    ts = str(int(clock.now().timestamp()))
    headers = {
        "Content-Type": "application/json",
        "X-Timestamp": ts,
        "X-Signature": sign_webhook(SECRET, ts, raw),
    }
    if delivery_id is not None:
        headers["X-Delivery-Id"] = delivery_id
    return headers


def test_duplicate_signed_webhook_creates_one_run_on_postgres(env):
    payload = _payload()
    raw = _raw(payload)
    headers = _headers(env["clock"], raw, delivery_id="delivery-pg-0001")

    first = env["client"].post("/webhooks/github", content=raw, headers=headers)
    replay = env["client"].post("/webhooks/github", content=raw, headers=headers)
    assert first.status_code == 201, first.text
    assert replay.status_code == 200
    assert replay.json()["id"] == first.json()["id"]

    runs, total = env["repo"].list_runs(limit=10)
    assert total == 1
    run = runs[0]
    assert run.trigger_type == "webhook"
    assert run.trigger_key == "delivery-pg-0001"
    assert run.schedule_id is None and run.status.value == "queued"
    events, event_total = env["repo"].list_events(run.id)
    assert event_total == 2
    assert [e.type for e in events] == ["run.created", "run.queued"]
    assert len(env["queue"].enqueued) == 1

    changed_raw = _raw(_payload(input={"message": "changed"}))
    conflict = env["client"].post(
        "/webhooks/github",
        content=changed_raw,
        headers=_headers(env["clock"], changed_raw, delivery_id="delivery-pg-0001"),
    )
    assert conflict.status_code == 409
    assert env["repo"].list_runs(limit=10)[1] == 1


def test_concurrent_duplicate_webhook_trigger_creates_one_run_on_postgres(env):
    clock = FakeClock()
    key = f"delivery-race-{uuid.uuid4().hex[:8]}"
    barrier = threading.Barrier(2)

    def go():
        barrier.wait(timeout=5)
        return env["service"].create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "race"},
            idempotency_key=key,
            timeout_seconds=30,
            max_attempts=3,
            trigger_type="webhook",
            trigger_key=key,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: go(), range(2)))

    assert len({r.run.id for r in results}) == 1
    assert sorted(r.created for r in results) == [False, True]
    runs, total = env["repo"].list_runs(limit=10)
    assert total == 1 and runs[0].trigger_key == key
    events, event_total = env["repo"].list_events(runs[0].id)
    assert event_total == 2
    _ = clock
