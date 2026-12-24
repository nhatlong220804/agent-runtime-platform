"""M5-T03 unit tests: fixture seed script planning and idempotent seeding."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock

ROOT = Path(__file__).resolve().parents[2]


def load_module():
    spec = importlib.util.spec_from_file_location(
        "seed_fixtures_script", ROOT / "scripts" / "seed_fixtures.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


seed = load_module()


def test_seed_plan_for_smoke_subset_is_deterministic():
    plan = seed.build_seed_plan(subset="smoke", name="rag-golden-smoke")
    assert plan["name"] == "rag-golden-smoke"
    assert plan["source"] == "rag-banking-assistant"
    assert plan["subset"] == "smoke"
    assert plan["item_count"] == 5
    assert len(plan["hash"]) == 64
    assert plan["sample_names"] == ["q-001", "q-003", "q-006", "q-013", "q-016"]
    assert seed.build_seed_plan(subset="smoke", name="rag-golden-smoke") == plan

    all_plan = seed.build_seed_plan(subset="all", name="rag-golden-all")
    assert all_plan["item_count"] == 150
    assert all_plan["hash"] != plan["hash"]


def test_seed_fixture_set_is_idempotent_in_memory():
    repo = InMemoryRepository()
    clock = FakeClock()
    first = seed.seed_fixture_set(
        repo, name="rag-golden-smoke", subset="smoke", clock=clock
    )
    assert first["created"] is True
    assert first["fixture_set"].item_count == 5
    assert repo.get_fixture_set(first["fixture_set"].id) is not None
    fixtures, total = repo.list_fixtures(first["fixture_set"].id, limit=10, offset=0)
    assert total == 5
    assert [item.name for item in fixtures][:2] == ["q-001", "q-003"]

    second = seed.seed_fixture_set(
        repo, name="other-name", subset="smoke", clock=clock
    )
    assert second["created"] is False
    assert second["fixture_set"].id == first["fixture_set"].id
    assert len(repo.list_fixture_sets()) == 1
