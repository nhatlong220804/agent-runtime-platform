"""M5-T12 unit tests: real two-version diff evidence script helpers and flow."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "run_real_version_diff_script", ROOT / "scripts" / "run_real_version_diff.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


script = load_script()


def test_version_specs_pin_deliberate_change_and_config_hash():
    base = script.build_version_spec(script.BASELINE_VERSION, script.BASELINE_SETTINGS)
    candidate = script.build_version_spec(
        script.CANDIDATE_VERSION, script.CANDIDATE_SETTINGS
    )
    assert base["settings"]["min_overlap"] == 0.3
    assert candidate["settings"]["min_overlap"] == 0.95
    assert {
        key: value for key, value in base["settings"].items() if key != "min_overlap"
    } == {
        key: value for key, value in candidate["settings"].items() if key != "min_overlap"
    }
    assert base["model"] == candidate["model"] == script.MODEL
    assert base["prompt_ref"].startswith("sha256:")
    assert len(base["_config_hash"]) == 64
    assert base["_config_hash"] != candidate["_config_hash"]

    existing = dict(candidate)
    existing.pop("_config_hash")
    assert script.version_matches(existing, candidate)
    changed = dict(existing)
    changed["settings"] = {**candidate["settings"], "min_overlap": 0.3}
    assert not script.version_matches(changed, candidate)


def test_outcome_matrix_counts_only_compared_pairs():
    items = [
        {"outcome_base": "answered", "outcome_candidate": "refused"},
        {"outcome_base": "answered", "outcome_candidate": "answered"},
        {"outcome_base": "answered", "outcome_candidate": "refused"},
        {
            "outcome_base": "answered",
            "outcome_candidate": None,
            "excluded_side": "candidate",
        },
        {"outcome_base": "refused", "outcome_candidate": "refused"},
    ]
    assert script.outcome_matrix(items) == [
        {"outcome_base": "answered", "outcome_candidate": "answered", "count": 1},
        {"outcome_base": "answered", "outcome_candidate": "refused", "count": 2},
        {"outcome_base": "refused", "outcome_candidate": "refused", "count": 1},
    ]


def test_select_explanation_refs_prefers_regressions_then_excluded_then_clean():
    items = [
        {"fixture_name": "q-001", "flags": [], "excluded_side": None},
        {"fixture_name": "q-002", "flags": ["outcome_changed"], "excluded_side": None},
        {"fixture_name": "q-003", "flags": ["outcome_changed"], "excluded_side": None},
        {"fixture_name": "q-004", "flags": [], "excluded_side": "base"},
        {"fixture_name": "q-005", "flags": ["new_failure"], "excluded_side": None},
    ]
    assert script.select_explanation_refs(items, regression_limit=2) == [
        "q-002",
        "q-003",
        "q-004",
        "q-001",
    ]


def test_preregistration_records_expected_direction_before_run():
    fixture_set = {"name": "rag-golden-v2-all", "source": "rag-banking-assistant",
                   "item_count": 150, "hash": "f" * 64}
    base = script.build_version_spec(script.BASELINE_VERSION, script.BASELINE_SETTINGS)
    candidate = script.build_version_spec(
        script.CANDIDATE_VERSION, script.CANDIDATE_SETTINGS
    )
    prereg = script.build_preregistration(
        fixture_set=fixture_set,
        base_spec=base,
        candidate_spec=candidate,
        recorded_at="2026-12-24T00:00:00Z",
    )
    assert prereg["recorded_at"] == "2026-12-24T00:00:00Z"
    assert prereg["fixture_set"]["hash"] == "f" * 64
    assert "answered -> refused" in prereg["expected_direction"]
    assert prereg["base"]["_config_hash"] != prereg["candidate"]["_config_hash"]
    assert prereg["diff_settings"] == script.DIFF_SETTINGS


def test_run_writes_preregistration_before_post_diff_and_saves_evidence(
    monkeypatch, tmp_path
):
    fixture_set = {
        "id": "set-1",
        "name": "rag-golden-v2-all",
        "source": "rag-banking-assistant",
        "item_count": 150,
        "hash": "e" * 64,
    }
    base = {"id": "ver-base", "version": "1.0.0", **{
        k: v
        for k, v in script.build_version_spec("1.0.0", script.BASELINE_SETTINGS).items()
        if k not in {"version", "_config_hash"}
    }}
    candidate = {"id": "ver-candidate", "version": "1.1.0", **{
        k: v
        for k, v in script.build_version_spec("1.1.0", script.CANDIDATE_SETTINGS).items()
        if k not in {"version", "_config_hash"}
    }}
    items = [
        {
            "fixture_id": "fix-1",
            "fixture_name": "q-002",
            "base_run_id": "run-b1",
            "candidate_run_id": "run-c1",
            "outcome_base": "answered",
            "outcome_candidate": "refused",
            "flags": ["outcome_changed"],
            "explanation_codes": ["outcome_changed"],
            "excluded_side": None,
        },
        {
            "fixture_id": "fix-2",
            "fixture_name": "q-003",
            "base_run_id": "run-b2",
            "candidate_run_id": "run-c2",
            "outcome_base": "answered",
            "outcome_candidate": "answered",
            "flags": [],
            "explanation_codes": [],
            "excluded_side": None,
        },
    ]
    prereg_path = tmp_path / "prereg.json"
    output_path = tmp_path / "evidence.json"
    calls = []
    prereg_existed_before_diff = []

    def fake_request(base_url, method, path, body=None, *, timeout=20.0):
        calls.append((method, path, body))
        if path == "/health/ready":
            return 200, {"status": "ok"}
        if method == "GET" and path == "/fixture-sets":
            return 200, {"items": [], "count": 0}
        if method == "POST" and path == "/fixture-sets":
            return 201, fixture_set
        if method == "POST" and path.startswith("/agents/"):
            return 201, base if body["version"] == "1.0.0" else candidate
        if method == "POST" and path == "/diffs":
            prereg_existed_before_diff.append(prereg_path.exists())
            return 202, {"diff_id": "diff-1", "status": "queued"}
        if path == "/diffs/diff-1":
            return 200, {
                "id": "diff-1",
                "status": "succeeded",
                "summary": {
                    "n_fixtures": 150,
                    "compared": 150,
                    "excluded": 0,
                    "outcome_changed": 44,
                    "new_failure": 0,
                    "latency_regression": 0,
                },
                "provenance": {"uncontrolled": False},
                "regressions": [{"fixture_id": "fix-1", "flags": ["outcome_changed"]}],
                "fixed_failures": [],
                "exclusions": [],
                "error_code": None,
            }
        if path.startswith("/diffs/diff-1/items?limit=100&offset=0"):
            return 200, {"items": items[:1], "limit": 100, "offset": 0, "count": 2}
        if path.startswith("/diffs/diff-1/items?limit=100&offset=1"):
            return 200, {"items": items[1:], "limit": 100, "offset": 1, "count": 2}
        if path in {"/diffs/diff-1/items/q-002", "/diffs/diff-1/items/q-003"}:
            ref = path.rsplit("/", 1)[-1]
            item = next(row for row in items if row["fixture_name"] == ref)
            return 200, item
        raise AssertionError(f"unexpected request {method} {path}")

    monkeypatch.setattr(script, "_request", fake_request)
    evidence = script.run(
        base_url="http://api.test",
        output=output_path,
        preregister=prereg_path,
        poll_interval=0.01,
        regression_limit=5,
    )

    assert prereg_existed_before_diff == [True]
    assert calls[0] == ("GET", "/health/ready", None)
    assert prereg_path.exists()
    prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
    assert prereg["recorded_at"]
    assert prereg["expected_direction"] == script.EXPECTED_DIRECTION
    assert output_path.exists()
    saved = json.loads(output_path.read_text(encoding="utf-8"))
    assert saved["diff_id"] == "diff-1"
    assert saved["items_count"] == 2
    assert saved["outcome_matrix"] == [
        {"outcome_base": "answered", "outcome_candidate": "answered", "count": 1},
        {"outcome_base": "answered", "outcome_candidate": "refused", "count": 1},
    ]
    assert [row["fixture_name"] for row in saved["explanations"]] == ["q-002", "q-003"]
    assert evidence["summary"]["outcome_changed"] == 44
