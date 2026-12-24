"""M5-T03 API contract tests: fixture sets create/get/list and items pagination."""

from __future__ import annotations

import uuid

from agent_platform.fixtures.contracts import FixtureInput, fixture_set_hash

ITEMS = [
    {"name": "q-001", "payload": {"question": "fee?", "answer_hint": "5"}},
    {"name": "q-002", "payload": {"question": "limit?", "answer_hint": "50"}},
]


def test_create_explicit_fixture_set_and_paginated_items(env):
    created = env.client.post(
        "/fixture-sets",
        json={"name": "demo", "source": "rag-banking-assistant", "items": ITEMS},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    uuid.UUID(body["id"])
    assert body["name"] == "demo"
    assert body["source"] == "rag-banking-assistant"
    assert body["item_count"] == 2
    assert body["hash"] == fixture_set_hash(
        [FixtureInput(name=item["name"], payload=item["payload"]) for item in ITEMS]
    )
    assert body["created_at"] == "2026-01-01T09:00:00Z"

    detail = env.client.get(f"/fixture-sets/{body['id']}?limit=1&offset=1")
    assert detail.status_code == 200, detail.text
    payload = detail.json()
    assert payload["id"] == body["id"]
    assert payload["hash"] == body["hash"]
    assert payload["count"] == 2
    assert payload["limit"] == 1 and payload["offset"] == 1
    assert [item["name"] for item in payload["items"]] == ["q-002"]
    assert payload["items"][0]["payload"] == ITEMS[1]["payload"]
    assert len(payload["items"][0]["payload_hash"]) == 64
    assert payload["items"][0]["set_id"] == body["id"]
    uuid.UUID(payload["items"][0]["id"])

    default_page = env.client.get(f"/fixture-sets/{body['id']}").json()
    assert default_page["limit"] == 20 and default_page["offset"] == 0
    assert [item["name"] for item in default_page["items"]] == ["q-001", "q-002"]

    listing = env.client.get("/fixture-sets")
    assert listing.status_code == 200
    assert listing.json()["count"] == 1
    assert listing.json()["items"][0]["id"] == body["id"]
    assert "items" not in listing.json()["items"][0]


def test_hash_depends_only_on_items_and_golden_generator_works(env):
    first = env.client.post("/fixture-sets", json={"name": "a", "items": ITEMS})
    reordered = env.client.post(
        "/fixture-sets", json={"name": "b", "items": list(reversed(ITEMS))}
    )
    changed = env.client.post(
        "/fixture-sets",
        json={
            "name": "c",
            "items": [ITEMS[0], {"name": "q-002", "payload": {"question": "limit?"}}],
        },
    )
    assert first.status_code == 201
    assert reordered.status_code == 201
    assert changed.status_code == 201
    assert first.json()["hash"] == reordered.json()["hash"]
    assert first.json()["hash"] != changed.json()["hash"]
    assert first.json()["id"] != reordered.json()["id"]

    golden = env.client.post(
        "/fixture-sets",
        json={"name": "golden-smoke", "generator": "rag_golden_set", "subset": "smoke"},
    )
    assert golden.status_code == 201, golden.text
    golden_body = golden.json()
    assert golden_body["source"] == "rag-banking-assistant"
    assert golden_body["item_count"] == 5
    page = env.client.get(f"/fixture-sets/{golden_body['id']}?limit=2&offset=3").json()
    assert page["count"] == 5 and page["limit"] == 2 and page["offset"] == 3
    assert [item["name"] for item in page["items"]] == ["q-013", "q-016"]
    assert page["items"][0]["payload"]["family"] == "process"


def test_unknown_fixture_set_and_invalid_requests(env):
    unknown = env.client.get(f"/fixture-sets/{uuid.uuid4()}")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "fixture_set_not_found"
    malformed = env.client.get("/fixture-sets/not-a-uuid")
    assert malformed.status_code == 404
    assert malformed.json()["error"]["code"] == "fixture_set_not_found"

    bad_bodies = [
        {"name": "x"},
        {"name": " ", "items": ITEMS},
        {"name": "x", "items": ITEMS, "generator": "rag_golden_set"},
        {"name": "x", "generator": "unknown"},
        {"name": "x", "generator": "rag_golden_set", "subset": "unknown"},
        {"name": "x", "items": []},
        {"name": "x", "items": [{"name": "q", "payload": "text"}]},
        {"name": "x", "items": [{"name": "q", "payload": {}, "extra": 1}]},
        {"name": "x", "extra": 1, "items": ITEMS},
    ]
    for body in bad_bodies:
        response = env.client.post("/fixture-sets", json=body)
        assert response.status_code == 422, (body, response.text)
    assert env.client.get("/fixture-sets").json()["count"] == 0

    created = env.client.post("/fixture-sets", json={"name": "page", "items": ITEMS}).json()
    for query in ("limit=0", "limit=101", "offset=-1"):
        response = env.client.get(f"/fixture-sets/{created['id']}?{query}")
        assert response.status_code == 422, (query, response.text)
