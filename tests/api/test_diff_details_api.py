"""M5-T06 API contract tests: diff provenance/exclusions, items pagination/filter."""

from __future__ import annotations

import types
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from agent_platform.api.app import create_app
from agent_platform.diff.contracts import DiffItem

PROMPT_REF = "sha256:" + "a" * 64
ITEMS = [
    {"name": "q-001", "payload": {"message": "one"}},
    {"name": "q-002", "payload": {"message": "two"}},
    {"name": "q-003", "payload": {"message": "three"}},
    {"name": "q-004", "payload": {"message": "four"}},
]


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
        service=app.state.diff_service,
    )


def _seed(env, *, items=None):
    base = env.client.post(
        "/agents/rag-banking/versions",
        json={
            "version": "1.0.0",
            "model": "gpt-x",
            "prompt_ref": PROMPT_REF,
            "tools": [],
            "settings": {},
        },
    )
    candidate = env.client.post(
        "/agents/rag-banking/versions",
        json={
            "version": "2.0.0",
            "model": "gpt-x",
            "prompt_ref": PROMPT_REF,
            "tools": [],
            "settings": {},
        },
    )
    assert base.status_code == 201 and candidate.status_code == 201
    fixture_set = env.client.post(
        "/fixture-sets",
        json={"name": "smoke", "items": items or ITEMS},
    )
    assert fixture_set.status_code == 201, fixture_set.text
    fixtures, _ = env.repo.list_fixtures(fixture_set.json()["id"], limit=100, offset=0)
    by_name = {fixture.name: fixture for fixture in fixtures}
    return base.json()["id"], candidate.json()["id"], fixture_set.json()["id"], by_name


def _create_diff(env, base_id, candidate_id, fixture_set_id):
    created = env.client.post(
        "/diffs",
        json={
            "base_version_id": base_id,
            "candidate_version_id": candidate_id,
            "fixture_set_id": fixture_set_id,
        },
    )
    assert created.status_code == 202, created.text
    return created.json()["diff_id"]


def _item(
    diff_id: str,
    fixture_id: str,
    *,
    outcome_base="answered",
    outcome_candidate="answered",
    latency_base_ms=100,
    latency_candidate_ms=100,
    cost_base="0.100000",
    cost_candidate="0.100000",
    tokens_base=None,
    tokens_candidate=None,
    flags=None,
    codes=None,
    excluded_side=None,
    exclusion_reason=None,
):
    if tokens_base is None and cost_base is not None:
        tokens_base = {"tokens_in": 100, "tokens_out": 20}
    if tokens_candidate is None and cost_candidate is not None:
        tokens_candidate = {"tokens_in": 100, "tokens_out": 20}
    return DiffItem(
        id=str(uuid.uuid4()),
        diff_id=diff_id,
        fixture_id=fixture_id,
        base_run_id=str(uuid.uuid4()),
        candidate_run_id=str(uuid.uuid4()),
        outcome_base=outcome_base,
        outcome_candidate=outcome_candidate,
        latency_base_ms=latency_base_ms,
        latency_candidate_ms=latency_candidate_ms,
        cost_base=Decimal(cost_base) if cost_base is not None else None,
        cost_candidate=Decimal(cost_candidate) if cost_candidate is not None else None,
        tokens_base=tokens_base,
        tokens_candidate=tokens_candidate,
        flags=flags or [],
        explanation_codes=codes or [],
        excluded_side=excluded_side,
        exclusion_reason=exclusion_reason,
    )


def test_pending_diff_returns_empty_sections_and_items(diff_env):
    base_id, candidate_id, fixture_id, _ = _seed(diff_env)
    diff_id = _create_diff(diff_env, base_id, candidate_id, fixture_id)

    detail = diff_env.client.get(f"/diffs/{diff_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "queued"
    assert body["summary"] is None and body["provenance"] is None
    assert body["exclusions"] == []
    assert body["regressions"] == []
    assert body["fixed_failures"] == []

    items = diff_env.client.get(f"/diffs/{diff_id}/items")
    assert items.status_code == 200, items.text
    page = items.json()
    assert page == {"items": [], "limit": 20, "offset": 0, "count": 0}

    filtered = diff_env.client.get(f"/diffs/{diff_id}/items?flag=new_failure")
    assert filtered.status_code == 200
    assert filtered.json()["count"] == 0 and filtered.json()["items"] == []

    missing_item = diff_env.client.get(f"/diffs/{diff_id}/items/q-001")
    assert missing_item.status_code == 404
    assert missing_item.json()["error"]["code"] == "diff_item_not_found"

    for missing_diff in (str(uuid.uuid4()), "not-a-uuid"):
        response = diff_env.client.get(f"/diffs/{missing_diff}/items")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "diff_not_found"

    bad_flag = diff_env.client.get(f"/diffs/{diff_id}/items?flag=bogus")
    assert bad_flag.status_code == 422
    assert bad_flag.json()["error"]["code"] == "invalid_request"


def test_completed_diff_returns_provenance_exclusions_items_and_filters(diff_env):
    base_id, candidate_id, fixture_set_id, fixtures = _seed(diff_env)
    diff_id = _create_diff(diff_env, base_id, candidate_id, fixture_set_id)
    job = diff_env.service.mark_running(diff_id)
    assert job is not None

    first = _item(
        diff_id,
        fixtures["q-001"].id,
        outcome_candidate="failed",
        latency_candidate_ms=200,
        cost_candidate="0.020000",
        tokens_candidate={"tokens_in": 10, "tokens_out": 2},
        flags=["outcome_changed", "new_failure"],
        codes=["outcome_changed", "new_failure"],
    )
    second = _item(
        diff_id,
        fixtures["q-002"].id,
        outcome_candidate="unknown",
        latency_candidate_ms=None,
        cost_base="0.100000",
        cost_candidate=None,
        tokens_base={"tokens_in": 100, "tokens_out": 20},
        tokens_candidate=None,
        excluded_side="candidate",
        exclusion_reason="invalid_outcome",
    )
    third = _item(
        diff_id,
        fixtures["q-003"].id,
        outcome_base="failed",
        outcome_candidate="answered",
        latency_base_ms=500,
        latency_candidate_ms=100,
        cost_base="0.020000",
        cost_candidate="0.030000",
        tokens_base=None,
        tokens_candidate=None,
        flags=["outcome_changed", "fixed_failure"],
        codes=["outcome_changed", "fixed_failure"],
    )
    fourth = _item(
        diff_id,
        fixtures["q-004"].id,
        latency_base_ms=100,
        latency_candidate_ms=500,
        cost_base=None,
        cost_candidate=None,
        tokens_base=None,
        tokens_candidate=None,
        flags=["latency_regression"],
        codes=["latency_regression", "cost_unknown", "tokens_unknown"],
    )
    diff_env.repo.create_diff_items([first, second, third, fourth])

    summary = {
        "n_fixtures": 4,
        "compared": 3,
        "excluded": 1,
        "outcome_changed": 2,
        "new_failure": 1,
        "fixed_failure": 1,
        "latency_regression": 1,
        "cost_delta_sum": None,
        "tokens_in_sum": None,
        "tokens_out_sum": None,
        "unknown_cost_n": 2,
        "unknown_tokens_n": 2,
        "answered_base": 2,
        "answered_candidate": 2,
        "base_succeeded": 3,
        "candidate_succeeded": 3,
        "deadline_reached": False,
    }
    provenance = {
        "config_hashes": {"base": "a" * 64, "candidate": "b" * 64},
        "fixture_hash": "c" * 64,
        "concurrency": 4,
        "concurrency_base": 4,
        "concurrency_candidate": 4,
        "uncontrolled": False,
        "latency_threshold": {"min_ms": 50, "relative_percent": 20},
        "environment": {"runner": "echo"},
    }
    updated = diff_env.service.mark_succeeded(
        diff_id, summary=summary, provenance=provenance
    )
    assert updated is not None

    detail = diff_env.client.get(f"/diffs/{diff_id}")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["status"] == "succeeded"
    assert body["summary"] == summary
    assert body["provenance"] == provenance
    assert body["exclusions"] == [
        {
            "fixture_id": fixtures["q-002"].id,
            "side": "candidate",
            "reason": "invalid_outcome",
        }
    ]
    assert [row["fixture_id"] for row in body["regressions"]] == [
        fixtures["q-001"].id,
        fixtures["q-004"].id,
    ]
    assert body["regressions"][0] == {
        "fixture_id": fixtures["q-001"].id,
        "flags": ["outcome_changed", "new_failure"],
        "explanation_codes": ["outcome_changed", "new_failure"],
    }
    assert body["regressions"][1]["flags"] == ["latency_regression"]
    assert body["fixed_failures"] == [
        {
            "fixture_id": fixtures["q-003"].id,
            "flags": ["outcome_changed", "fixed_failure"],
            "explanation_codes": ["outcome_changed", "fixed_failure"],
        }
    ]

    listed = diff_env.client.get("/diffs?status=succeeded")
    assert listed.status_code == 200
    assert listed.json()["count"] == 1
    listed_body = listed.json()["items"][0]
    assert listed_body["exclusions"] == body["exclusions"]
    assert listed_body["regressions"] == body["regressions"]

    page = diff_env.client.get(f"/diffs/{diff_id}/items").json()
    assert page["limit"] == 20 and page["offset"] == 0 and page["count"] == 4
    assert [row["fixture_name"] for row in page["items"]] == [
        "q-001",
        "q-002",
        "q-003",
        "q-004",
    ]
    first_out = page["items"][0]
    assert first_out["id"] == first.id
    assert first_out["diff_id"] == diff_id
    assert first_out["fixture_id"] == fixtures["q-001"].id
    assert first_out["fixture_name"] == "q-001"
    assert first_out["base_run_id"] == first.base_run_id
    assert first_out["candidate_run_id"] == first.candidate_run_id
    assert first_out["outcome_base"] == "answered"
    assert first_out["outcome_candidate"] == "failed"
    assert first_out["latency_base_ms"] == 100
    assert first_out["latency_candidate_ms"] == 200
    assert first_out["cost_base"] == "0.100000"
    assert first_out["cost_candidate"] == "0.020000"
    assert first_out["tokens_base"] == {"tokens_in": 100, "tokens_out": 20}
    assert first_out["tokens_candidate"] == {"tokens_in": 10, "tokens_out": 2}
    assert first_out["flags"] == ["outcome_changed", "new_failure"]
    assert first_out["explanation_codes"] == ["outcome_changed", "new_failure"]
    assert first_out["excluded_side"] is None and first_out["exclusion_reason"] is None

    excluded_out = page["items"][1]
    assert excluded_out["cost_candidate"] is None
    assert excluded_out["tokens_candidate"] is None
    assert excluded_out["excluded_side"] == "candidate"
    assert excluded_out["exclusion_reason"] == "invalid_outcome"
    assert excluded_out["outcome_candidate"] == "unknown"
    assert excluded_out["flags"] == [] and excluded_out["explanation_codes"] == []

    paged = diff_env.client.get(
        f"/diffs/{diff_id}/items?limit=2&offset=1"
    ).json()
    assert paged["count"] == 4 and paged["limit"] == 2 and paged["offset"] == 1
    assert [row["fixture_name"] for row in paged["items"]] == ["q-002", "q-003"]

    by_flag = diff_env.client.get(
        f"/diffs/{diff_id}/items?flag=new_failure"
    ).json()
    assert by_flag["count"] == 1
    assert [row["fixture_name"] for row in by_flag["items"]] == ["q-001"]
    assert diff_env.client.get(
        f"/diffs/{diff_id}/items?flag=latency_regression"
    ).json()["count"] == 1
    fixed_filter = diff_env.client.get(
        f"/diffs/{diff_id}/items?flag=fixed_failure"
    ).json()
    assert fixed_filter["count"] == 1
    assert [row["fixture_name"] for row in fixed_filter["items"]] == ["q-003"]
    assert diff_env.client.get(
        f"/diffs/{diff_id}/items?flag=cost_delta"
    ).json()["count"] == 0
    changed = diff_env.client.get(
        f"/diffs/{diff_id}/items?flag=outcome_changed&limit=1"
    ).json()
    assert changed["count"] == 2 and len(changed["items"]) == 1
    assert changed["items"][0]["fixture_name"] == "q-001"

    detail_item = diff_env.client.get(f"/diffs/{diff_id}/items/{first.fixture_id}")
    assert detail_item.status_code == 200, detail_item.text
    assert detail_item.json() == first_out
    by_name = diff_env.client.get(f"/diffs/{diff_id}/items/q-003")
    assert by_name.status_code == 200
    assert by_name.json()["fixture_id"] == fixtures["q-003"].id
    missing = diff_env.client.get(
        f"/diffs/{diff_id}/items/{uuid.uuid4()}"
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "diff_item_not_found"

    for query in ("flag=bogus", "limit=101", "offset=-1", "limit=0"):
        response = diff_env.client.get(f"/diffs/{diff_id}/items?{query}")
        assert response.status_code == 422, (query, response.text)
    assert diff_env.client.get(
        f"/diffs/{diff_id}/items?limit=101"
    ).json()["error"]["code"] == "invalid_request"
    assert diff_env.client.get(
        f"/diffs/{diff_id}/items?flag=bogus"
    ).json()["error"]["code"] == "invalid_request"


def test_failed_diff_returns_exclusions_and_persisted_items(diff_env):
    base_id, candidate_id, fixture_set_id, fixtures = _seed(
        diff_env,
        items=[ITEMS[0]],
    )
    diff_id = _create_diff(diff_env, base_id, candidate_id, fixture_set_id)
    assert diff_env.service.mark_running(diff_id) is not None
    excluded = _item(
        diff_id,
        fixtures["q-001"].id,
        outcome_base="unknown",
        outcome_candidate="unknown",
        latency_base_ms=None,
        latency_candidate_ms=None,
        cost_base=None,
        cost_candidate=None,
        tokens_base=None,
        tokens_candidate=None,
        excluded_side="both",
        exclusion_reason="base_timeout+candidate_timeout",
    )
    diff_env.repo.create_diff_items([excluded])
    failed = diff_env.service.mark_failed(
        diff_id,
        error_code="base_run_failures",
        summary={
            "n_fixtures": 1,
            "compared": 0,
            "excluded": 1,
            "base_succeeded": 0,
            "candidate_succeeded": 0,
            "deadline_reached": True,
        },
        provenance={"concurrency": 4, "uncontrolled": False},
    )
    assert failed is not None

    detail = diff_env.client.get(f"/diffs/{diff_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "base_run_failures"
    assert body["summary"]["excluded"] == 1
    assert body["provenance"] == {"concurrency": 4, "uncontrolled": False}
    assert body["exclusions"] == [
        {
            "fixture_id": fixtures["q-001"].id,
            "side": "both",
            "reason": "base_timeout+candidate_timeout",
        }
    ]
    assert body["regressions"] == []
    assert body["fixed_failures"] == []

    items = diff_env.client.get(f"/diffs/{diff_id}/items").json()
    assert items["count"] == 1 and items["limit"] == 20 and items["offset"] == 0
    assert items["items"][0]["excluded_side"] == "both"
    assert items["items"][0]["exclusion_reason"] == "base_timeout+candidate_timeout"
    assert items["items"][0]["flags"] == []
    assert items["items"][0]["cost_base"] is None
    assert items["items"][0]["tokens_candidate"] is None

    # Failed jobs that never reached item creation still return valid empty pages.
    other_id = _create_diff(diff_env, base_id, candidate_id, fixture_set_id)
    assert diff_env.service.mark_running(other_id) is not None
    assert diff_env.service.mark_failed(other_id, error_code="queue_unavailable") is not None
    other_items = diff_env.client.get(f"/diffs/{other_id}/items").json()
    assert other_items == {"items": [], "limit": 20, "offset": 0, "count": 0}
    other_detail = diff_env.client.get(f"/diffs/{other_id}").json()
    assert other_detail["status"] == "failed"
    assert other_detail["exclusions"] == []
    assert other_detail["regressions"] == []
    assert other_detail["summary"] is None and other_detail["provenance"] is None
