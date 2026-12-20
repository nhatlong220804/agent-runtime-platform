from __future__ import annotations

import uuid
from datetime import UTC, datetime

SCHEDULE_PAYLOAD = {
    "agent_name": "echo",
    "agent_version": "0.1.0",
    "cron_expr": "*/5 * * * *",
    "timezone": "UTC",
    "input": {"message": "hi"},
    "timeout_seconds": 30,
    "max_attempts": 3,
    "enabled": True,
}


def test_post_schedules_creates_schedule_201(env):
    resp = env.client.post("/schedules", json=SCHEDULE_PAYLOAD)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    uuid.UUID(body["id"])
    assert body["agent_name"] == "echo" and body["agent_version"] == "0.1.0"
    assert body["cron_expr"] == "*/5 * * * *" and body["timezone"] == "UTC"
    assert body["input"] == {"message": "hi", "work_seconds": 0.0, "fail_times": 0}
    assert body["timeout_seconds"] == 30 and body["max_attempts"] == 3
    assert body["enabled"] is True
    assert body["next_run_at"] == "2026-01-01T09:05:00Z"
    assert body["last_slot_utc"] is None
    assert body["created_at"] == "2026-01-01T09:00:00Z"
    assert body["updated_at"] == "2026-01-01T09:00:00Z"
    assert env.repo.get_schedule(body["id"]) is not None


def test_post_schedules_validation_errors_return_422_without_persisting(env):
    bad_cases = [
        {**SCHEDULE_PAYLOAD, "cron_expr": "not a cron"},
        {**SCHEDULE_PAYLOAD, "cron_expr": "*/5 * * * * *"},
        {**SCHEDULE_PAYLOAD, "timezone": "Mars/Olympus"},
        {**SCHEDULE_PAYLOAD, "input": {"unknown": 1}},
        {**SCHEDULE_PAYLOAD, "input": {}},
        {**SCHEDULE_PAYLOAD, "timeout_seconds": 0},
        {**SCHEDULE_PAYLOAD, "max_attempts": 11},
        {**SCHEDULE_PAYLOAD, "agent_name": ""},
        {**SCHEDULE_PAYLOAD, "extra_field": 1},
        {k: v for k, v in SCHEDULE_PAYLOAD.items() if k != "cron_expr"},
    ]
    for payload in bad_cases:
        resp = env.client.post("/schedules", json=payload)
        assert resp.status_code == 422, (payload, resp.status_code, resp.text)
    assert env.repo.list_schedules() == []


def test_get_schedules_filters_enabled_and_orders_by_next_run_at(env):
    first = env.client.post("/schedules", json=SCHEDULE_PAYLOAD).json()
    daily = env.client.post(
        "/schedules",
        json={**SCHEDULE_PAYLOAD, "cron_expr": "0 9 * * *", "enabled": True},
    ).json()
    patched = env.client.patch(f"/schedules/{first['id']}", json={"enabled": False})
    assert patched.status_code == 200

    listing = env.client.get("/schedules").json()
    assert listing["count"] == 2
    # */5 is next at 09:05 today; 0 9 is next at 09:00 tomorrow (strictly after the 09:00 clock).
    assert [item["id"] for item in listing["items"]] == [first["id"], daily["id"]]
    assert all("next_run_at" in item for item in listing["items"])

    enabled = env.client.get("/schedules?enabled=true").json()
    assert enabled["count"] == 1 and enabled["items"][0]["id"] == daily["id"]
    disabled = env.client.get("/schedules?enabled=false").json()
    assert disabled["count"] == 1 and disabled["items"][0]["id"] == first["id"]
    assert env.client.get("/schedules?enabled=maybe").status_code == 422


def test_patch_schedule_enable_change_expression_and_errors(env):
    created = env.client.post("/schedules", json=SCHEDULE_PAYLOAD).json()
    schedule_id = created["id"]

    disabled = env.client.patch(f"/schedules/{schedule_id}", json={"enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["enabled"] is False
    assert disabled.json()["next_run_at"] == created["next_run_at"]

    env.clock.advance(120)  # 09:02
    updated = env.client.patch(
        f"/schedules/{schedule_id}",
        json={"enabled": True, "cron_expr": "*/10 * * * *"},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["enabled"] is True and body["cron_expr"] == "*/10 * * * *"
    assert body["next_run_at"] == "2026-01-01T09:10:00Z"
    assert body["updated_at"] == "2026-01-01T09:02:00Z"

    missing = env.client.patch(f"/schedules/{uuid.uuid4()}", json={"enabled": False})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "schedule_not_found"
    assert env.client.patch("/schedules/not-a-uuid", json={"enabled": False}).status_code == 404

    bad_bodies = [
        {},
        {"enabled": None},
        {"cron_expr": "bad cron"},
        {"timezone": "Mars/Olympus"},
        {"bogus": True},
    ]
    for body in bad_bodies:
        resp = env.client.patch(f"/schedules/{schedule_id}", json=body)
        assert resp.status_code == 422, (body, resp.status_code, resp.text)
    stored = env.repo.get_schedule(schedule_id)
    assert stored is not None
    assert stored.next_run_at == datetime(2026, 1, 1, 9, 10, tzinfo=UTC)
    assert stored.cron_expr == "*/10 * * * *" and stored.enabled is True
