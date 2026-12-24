"""M5-T04 API contract tests: async diff job create/list/get and validation."""

from __future__ import annotations

import types
import uuid

import pytest
from fastapi.testclient import TestClient

from agent_platform.api.app import create_app

PROMPT_REF = "sha256:" + "a" * 64


@pytest.fixture
def diff_env(test_settings, clock, repo, queue):
    app = create_app(
        settings=test_settings,
        repository=repo,
        queue=queue,
        clock=clock,
    )
    return types.SimpleNamespace(
        app=app,
        client=TestClient(app),
        repo=repo,
        queue=queue,
        clock=clock,
        settings=test_settings,
    )


def _seed(env):
    base = env.client.post(
        "/agents/rag-banking/versions",
        json={
            "version": "1.0.0",
            "model": "gpt-x",
            "prompt_ref": PROMPT_REF,
            "tools": [],
            "settings": {"retrieval_k": 5},
        },
    )
    assert base.status_code == 201, base.text
    candidate = env.client.post(
        "/agents/rag-banking/versions",
        json={
            "version": "2.0.0",
            "model": "gpt-x",
            "prompt_ref": PROMPT_REF,
            "tools": [],
            "settings": {"retrieval_k": 7},
        },
    )
    assert candidate.status_code == 201, candidate.text
    fixture_set = env.client.post(
        "/fixture-sets",
        json={
            "name": "smoke",
            "items": [
                {"name": "q-001", "payload": {"message": "one"}},
                {"name": "q-002", "payload": {"message": "two"}},
            ],
        },
    )
    assert fixture_set.status_code == 201, fixture_set.text
    return base.json()["id"], candidate.json()["id"], fixture_set.json()["id"]


def test_post_diff_returns_202_queued_and_enqueues_once(diff_env):
    base_id, candidate_id, fixture_id = _seed(diff_env)
    response = diff_env.client.post(
        "/diffs",
        json={
            "base_version_id": base_id,
            "candidate_version_id": candidate_id,
            "fixture_set_id": fixture_id,
            "settings": {"concurrency": 2, "timeout_seconds": 12},
        },
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert set(body) == {"diff_id", "status"}
    assert body["status"] == "queued"
    uuid.UUID(body["diff_id"])
    job = diff_env.repo.get_diff_job(body["diff_id"])
    assert job is not None
    assert job.settings["concurrency"] == 2
    assert job.settings["timeout_seconds"] == 12
    assert job.settings["max_attempts"] == diff_env.settings.run_default_max_attempts
    assert (
        job.settings["wait_timeout_seconds"]
        == diff_env.settings.diff_default_wait_timeout_seconds
    )
    assert diff_env.queue.enqueued_diffs == [body["diff_id"]]

    fetched = diff_env.client.get(f"/diffs/{body['diff_id']}")
    assert fetched.status_code == 200
    fetched_body = fetched.json()
    assert fetched_body["id"] == body["diff_id"]
    assert fetched_body["status"] == "queued"
    assert fetched_body["base_version_id"] == base_id
    assert fetched_body["candidate_version_id"] == candidate_id
    assert fetched_body["fixture_set_id"] == fixture_id
    assert fetched_body["settings"] == job.settings
    assert fetched_body["summary"] is None
    assert fetched_body["provenance"] is None
    assert fetched_body["error_code"] is None
    assert fetched_body["started_at"] is None and fetched_body["finished_at"] is None

    listed = diff_env.client.get("/diffs?status=queued")
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    assert listed.json()["items"][0]["id"] == body["diff_id"]
    assert diff_env.client.get("/diffs?status=succeeded").json()["count"] == 0


def test_diff_unknown_ids_validation_and_queue_unavailable(diff_env):
    base_id, candidate_id, fixture_id = _seed(diff_env)
    base_payload = {
        "base_version_id": base_id,
        "candidate_version_id": candidate_id,
        "fixture_set_id": fixture_id,
    }

    for bad in (
        {**base_payload, "base_version_id": str(uuid.uuid4())},
        {**base_payload, "candidate_version_id": str(uuid.uuid4())},
        {**base_payload, "base_version_id": "not-a-uuid"},
        {**base_payload, "candidate_version_id": "not-a-uuid"},
    ):
        response = diff_env.client.post("/diffs", json=bad)
        assert response.status_code == 404, (bad, response.text)
        assert response.json()["error"]["code"] == "agent_version_not_found"
    for fixture in (str(uuid.uuid4()), "not-a-uuid"):
        response = diff_env.client.post(
            "/diffs", json={**base_payload, "fixture_set_id": fixture}
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "fixture_set_not_found"

    for bad_settings in (
        {"concurrency": 0},
        {"concurrency": 33},
        {"timeout_seconds": 0},
        {"max_attempts": 11},
        {"wait_timeout_seconds": 0},
        {"wait_timeout_seconds": 7201},
        {"unknown": 1},
    ):
        response = diff_env.client.post(
            "/diffs", json={**base_payload, "settings": bad_settings}
        )
        assert response.status_code == 422, (bad_settings, response.text)

    for bad_body in (
        {**base_payload, "extra": 1},
        {"base_version_id": base_id, "candidate_version_id": candidate_id},
        {**base_payload, "settings": "not-an-object"},
    ):
        response = diff_env.client.post("/diffs", json=bad_body)
        assert response.status_code == 422, (bad_body, response.text)

    assert diff_env.client.get(f"/diffs/{uuid.uuid4()}").status_code == 404
    malformed = diff_env.client.get("/diffs/not-a-uuid")
    assert malformed.status_code == 404
    assert malformed.json()["error"]["code"] == "diff_not_found"
    bad_status = diff_env.client.get("/diffs?status=bogus")
    assert bad_status.status_code == 422
    assert bad_status.json()["error"]["code"] == "invalid_request"

    # Queue dispatch failure keeps the durable queued job and returns 503.
    diff_env.queue.fail_next = True
    failed = diff_env.client.post("/diffs", json=base_payload)
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "queue_unavailable"
    assert diff_env.client.get("/diffs?status=queued").json()["count"] == 1
