"""M5-T03 unit tests: fixture-set service, validation and pagination."""

from __future__ import annotations

import uuid

import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import InvalidRequest
from agent_platform.fixtures.contracts import FixtureInput, fixture_payload_hash, fixture_set_hash
from agent_platform.fixtures.errors import FixtureSetNotFound
from agent_platform.fixtures.loader import load_golden_fixtures
from agent_platform.fixtures.service import FixtureSetService

ITEMS = [
    {"name": "q-002", "payload": {"question": "limit?", "answer_hint": "50"}},
    {"name": "q-001", "payload": {"question": "fee?", "answer_hint": "5"}},
]


def _service(repo: InMemoryRepository | None = None, settings: Settings | None = None):
    repository = repo if repo is not None else InMemoryRepository()
    clock = FakeClock()
    return repository, clock, FixtureSetService(repository, clock, settings or Settings())


def test_create_explicit_fixture_set_persists_items_and_canonical_hash():
    repo, clock, service = _service()
    created = service.create_fixture_set(
        name="demo-set", source="rag-banking-assistant", items=ITEMS
    )
    assert uuid.UUID(created.id)
    assert created.name == "demo-set"
    assert created.source == "rag-banking-assistant"
    assert created.item_count == 2
    assert created.created_at == clock.now()
    assert created.hash == fixture_set_hash(
        [
            FixtureInput(name="q-001", payload=ITEMS[1]["payload"]),
            FixtureInput(name="q-002", payload=ITEMS[0]["payload"]),
        ]
    )
    assert repo.get_fixture_set(created.id) == created

    fixtures, total, limit, offset = service.list_fixtures(created.id)
    assert total == 2 and limit == 20 and offset == 0
    assert [item.name for item in fixtures] == ["q-001", "q-002"]
    assert fixtures[0].set_id == created.id
    assert fixtures[0].payload == ITEMS[1]["payload"]
    assert fixtures[0].payload_hash == fixture_payload_hash(ITEMS[1]["payload"])
    assert repo.find_fixture_set_by_hash(created.hash) == created

    # Reordering input items, or renaming the set/source, does not change the content hash.
    same_items = service.create_fixture_set(
        name="other", source="explicit", items=list(reversed(ITEMS))
    )
    assert same_items.hash == created.hash
    assert same_items.id != created.id
    assert repo.find_fixture_set_by_hash(created.hash).id == created.id

    # Changing an item payload changes the hash.
    changed = service.create_fixture_set(
        name="demo-set",
        source="rag-banking-assistant",
        items=[ITEMS[0], {"name": "q-001", "payload": {"question": "fee?", "answer_hint": "6"}}],
    )
    assert changed.hash != created.hash

    default_source = service.create_fixture_set(name="default-source", items=ITEMS)
    assert default_source.source == "explicit"

    listed = service.list_fixture_sets()
    assert {item.id for item in listed} == {
        created.id,
        same_items.id,
        changed.id,
        default_source.id,
    }


def test_golden_generator_subsets_and_pagination():
    repo, _, service = _service()
    smoke = service.create_fixture_set(
        name="golden-smoke", generator="rag_golden_set", subset="smoke"
    )
    assert smoke.source == "rag-banking-assistant"
    assert smoke.item_count == 5
    assert smoke.hash == fixture_set_hash(load_golden_fixtures("smoke"))
    fixtures, total, limit, offset = service.list_fixtures(smoke.id, limit=2, offset=1)
    assert [item.name for item in fixtures] == ["q-003", "q-006"]
    assert total == 5 and limit == 2 and offset == 1
    assert fixtures[0].payload["type"] == "amount"

    full = service.create_fixture_set(name="golden-all", generator="rag_golden_set")
    assert full.item_count == 150
    assert full.hash != smoke.hash
    page, total, limit, offset = service.list_fixtures(full.id, limit=50, offset=145)
    assert total == 150 and limit == 50 and offset == 145
    assert [item.name for item in page] == [f"q-{index:03d}" for index in range(146, 151)]
    empty, total, _, _ = service.list_fixtures(full.id, offset=500)
    assert empty == [] and total == 150

    for kwargs in (
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
    ):
        with pytest.raises(InvalidRequest):
            service.list_fixtures(full.id, **kwargs)

    with pytest.raises(FixtureSetNotFound) as exc:
        service.get_fixture_set(str(uuid.uuid4()))
    assert exc.value.code == "fixture_set_not_found"
    assert exc.value.http_status == 404
    with pytest.raises(FixtureSetNotFound):
        service.get_fixture_set("not-a-uuid")
    with pytest.raises(FixtureSetNotFound):
        service.list_fixtures(str(uuid.uuid4()))
    assert repo.get_fixture_set(str(uuid.uuid4())) is None


def test_validation_of_modes_items_payloads_and_names():
    _, _, service = _service()
    bad_calls = [
        {"name": " "},
        {"name": "x" * 101},
        {"name": "x"},
        {"name": "x", "items": ITEMS, "generator": "rag_golden_set"},
        {"name": "x", "items": ITEMS, "subset": "all"},
        {"name": "x", "generator": "other"},
        {"name": "x", "generator": "rag_golden_set", "source": "explicit"},
        {"name": "x", "generator": "rag_golden_set", "subset": "unknown"},
        {"name": "x", "items": []},
        {"name": "x", "items": "not-a-list"},
        {"name": "x", "source": " ", "items": ITEMS},
        {"name": "x", "source": "s" * 101, "items": ITEMS},
        {"name": "x", "items": [{"name": "q-001"}]},
        {"name": "x", "items": [{"payload": {}}]},
        {"name": "x", "items": [{"name": "q-001", "payload": [], "extra": 1}]},
        {"name": "x", "items": [{"name": "q-001", "payload": "text"}]},
        {"name": "x", "items": [{"name": " ", "payload": {}}]},
        {"name": "x", "items": [{"name": "n" * 201, "payload": {}}]},
        {"name": "x", "items": [{"name": "dup", "payload": {}}, {"name": "dup", "payload": {}}]},
        {"name": "x", "items": [{"name": "q", "payload": {"bad": float("nan")}}]},
        {"name": "x", "items": [{"name": "q", "payload": {"blob": "x" * 20_000}}]},
        {
            "name": "x",
            "items": [{"name": f"n{index}", "payload": {}} for index in range(5001)],
        },
    ]
    for kwargs in bad_calls:
        with pytest.raises(InvalidRequest):
            service.create_fixture_set(**kwargs)


def test_seed_style_lookup_unknown_hash_and_list_fixture_sets_order():
    repo, clock, service = _service()
    first = service.create_fixture_set(name="alpha", items=ITEMS)
    clock.advance(seconds=5)
    second = service.create_fixture_set(
        name="beta", items=[{"name": "b", "payload": {"q": 2}}]
    )
    listed = service.list_fixture_sets()
    assert [item.name for item in listed] == ["beta", "alpha"]
    assert repo.find_fixture_set_by_hash("0" * 64) is None
    assert second.created_at > first.created_at
