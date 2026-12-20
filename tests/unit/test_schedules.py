from __future__ import annotations

import hashlib
from datetime import UTC, datetime

import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import InvalidRequest, ScheduleNotFound
from agent_platform.domain.models import chat_trigger_key
from agent_platform.service.schedules import ScheduleService

BASE = dict(
    agent_name="echo",
    agent_version="0.1.0",
    cron_expr="*/5 * * * *",
    timezone="UTC",
    input={"message": "hi"},
)


def make_service(
    clock: FakeClock | None = None,
) -> tuple[ScheduleService, InMemoryRepository, FakeClock]:
    clock = clock or FakeClock()
    repo = InMemoryRepository()
    return ScheduleService(repo, clock, Settings()), repo, clock


def test_create_schedule_sets_next_run_at_and_defaults():
    service, repo, clock = make_service()
    schedule = service.create_schedule(**BASE)
    assert schedule.id and len(schedule.id) == 36
    assert schedule.agent_name == "echo" and schedule.agent_version == "0.1.0"
    assert schedule.cron_expr == "*/5 * * * *" and schedule.timezone == "UTC"
    assert schedule.input == {"message": "hi"}
    assert schedule.timeout_seconds == 30 and schedule.max_attempts == 3
    assert schedule.enabled is True
    assert schedule.next_run_at == datetime(2026, 1, 1, 9, 5, tzinfo=UTC)
    assert schedule.last_slot_utc is None
    assert schedule.created_at == clock.now() and schedule.updated_at == clock.now()
    assert repo.get_schedule(schedule.id) == schedule


def test_create_schedule_respects_timezone_for_next_run_at():
    service, _, _ = make_service()
    # FakeClock default is 2026-01-01T09:00Z = 16:00 in Asia/Ho_Chi_Minh (+07:00), so the next
    # 09:00 local slot is 2026-01-02T02:00Z.
    schedule = service.create_schedule(
        **{**BASE, "cron_expr": "0 9 * * *", "timezone": "Asia/Ho_Chi_Minh"}
    )
    assert schedule.next_run_at == datetime(2026, 1, 2, 2, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    "overrides",
    [
        {"cron_expr": "not-a-cron"},
        {"cron_expr": "*/5 * * * * *"},
        {"cron_expr": "x" * 65},
        {"cron_expr": ""},
        {"timezone": "Mars/Olympus"},
        {"timezone": "x" * 65},
        {"timezone": ""},
        {"input": {"message": "x" * 20_000}},
        {"enabled": "yes"},
        {"timeout_seconds": 0},
        {"max_attempts": 11},
    ],
)
def test_create_schedule_rejects_invalid_fields(overrides):
    service, repo, _ = make_service()
    with pytest.raises(InvalidRequest):
        service.create_schedule(**{**BASE, **overrides})
    assert repo.list_schedules() == []


def test_patch_schedule_enable_disable_and_recompute_next_run():
    service, _, clock = make_service()
    schedule = service.create_schedule(**BASE)
    assert schedule.next_run_at == datetime(2026, 1, 1, 9, 5, tzinfo=UTC)

    clock.advance(120)  # 09:02
    unchanged = service.patch_schedule(schedule.id, changes={"enabled": True})
    assert unchanged == schedule

    disabled = service.patch_schedule(schedule.id, changes={"enabled": False})
    assert disabled.enabled is False
    assert disabled.next_run_at == schedule.next_run_at
    assert disabled.updated_at == datetime(2026, 1, 1, 9, 2, tzinfo=UTC)

    changed = service.patch_schedule(
        schedule.id, changes={"cron_expr": "*/10 * * * *"}
    )
    assert changed.enabled is False
    assert changed.cron_expr == "*/10 * * * *"
    assert changed.next_run_at == datetime(2026, 1, 1, 9, 10, tzinfo=UTC)

    clock.advance(60)  # 09:03
    enabled = service.patch_schedule(schedule.id, changes={"enabled": True})
    assert enabled.enabled is True
    assert enabled.next_run_at == datetime(2026, 1, 1, 9, 10, tzinfo=UTC)
    assert enabled.updated_at == datetime(2026, 1, 1, 9, 3, tzinfo=UTC)

    tz_changed = service.patch_schedule(
        schedule.id, changes={"timezone": "Asia/Ho_Chi_Minh", "cron_expr": "0 9 * * *"}
    )
    # 09:03Z = 16:03 local; next 09:00 local is 2026-01-02T02:00Z.
    assert tz_changed.next_run_at == datetime(2026, 1, 2, 2, 0, tzinfo=UTC)


def test_patch_schedule_validation_and_unknown_id():
    service, repo, clock = make_service()
    schedule = service.create_schedule(**BASE)
    clock.advance(60)
    with pytest.raises(ScheduleNotFound):
        service.patch_schedule("00000000-0000-0000-0000-000000000000", changes={"enabled": False})
    with pytest.raises(ScheduleNotFound):
        service.patch_schedule("not-a-uuid", changes={"enabled": False})
    for changes in (
        {},
        {"bogus": 1},
        {"enabled": None},
        {"enabled": "no"},
        {"cron_expr": "bad"},
        {"cron_expr": ""},
        {"cron_expr": "x" * 65},
        {"timezone": "Mars/Olympus"},
        {"timezone": ""},
    ):
        with pytest.raises(InvalidRequest):
            service.patch_schedule(schedule.id, changes=changes)
    assert repo.get_schedule(schedule.id) == schedule


def test_list_schedules_filters_by_enabled():
    service, _, clock = make_service()
    first = service.create_schedule(**BASE)
    clock.advance(300)  # 09:05: first */5 slot is 09:10 as well, so give second a later slot
    second = service.create_schedule(**{**BASE, "cron_expr": "*/10 * * * *"})
    service.patch_schedule(second.id, changes={"enabled": False})
    all_items = service.list_schedules()
    assert [s.id for s in all_items] == [first.id, second.id]
    enabled = service.list_schedules(enabled=True)
    assert [s.id for s in enabled] == [first.id]
    disabled = service.list_schedules(enabled=False)
    assert [s.id for s in disabled] == [second.id]


def test_chat_trigger_key_is_deterministic_hashed_and_agent_scoped():
    expected = hashlib.sha256(b"chat|echo|key-chat-0001").hexdigest()
    key = chat_trigger_key("echo", "key-chat-0001")
    assert key == expected and len(key) == 64
    assert key != "key-chat-0001"
    assert chat_trigger_key("echo", "key-chat-0001") == key
    assert chat_trigger_key("echo", "key-chat-0002") != key
    assert chat_trigger_key("other-agent", "key-chat-0001") != key
