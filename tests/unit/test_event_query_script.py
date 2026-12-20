from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


seed_mod = load_script("seed_events_script", "seed_events.py")
bench_mod = load_script("bench_event_query_script", "bench_event_query.py")


def test_plan_event_counts_distributes_exactly_with_optional_heavy_run():
    counts = seed_mod.plan_event_counts(100_000, 5_000, heavy_events=20_000)
    assert len(counts) == 5_000
    assert sum(counts) == 100_000
    assert counts[0] == 20_000
    assert max(counts[1:]) - min(counts[1:]) <= 1
    assert counts[1] >= 1

    even = seed_mod.plan_event_counts(100, 7, heavy_events=0)
    assert len(even) == 7 and sum(even) == 100
    assert max(even) - min(even) <= 1

    single = seed_mod.plan_event_counts(50, 1, heavy_events=20)
    assert single == [50]

    with pytest.raises(ValueError):
        seed_mod.plan_event_counts(100, 0)
    with pytest.raises(ValueError):
        seed_mod.plan_event_counts(100, 5, heavy_events=200)
    with pytest.raises(ValueError):
        seed_mod.plan_event_counts(0, 5)


def test_status_for_run_is_deterministic_and_mixed():
    statuses = {seed_mod.status_for_run(i) for i in range(100)}
    assert statuses <= {"succeeded", "failed", "queued", "timed_out"}
    assert len(statuses) >= 3
    assert [seed_mod.status_for_run(i) for i in range(20)] == [
        seed_mod.status_for_run(i) for i in range(20)
    ]


def test_bench_plan_helpers_extract_nodes_and_index_names():
    explain = [
        {
            "Plan": {
                "Node Type": "Index Scan",
                "Relation Name": "run_events",
                "Index Name": "ix_run_events_run_seq",
                "Actual Total Time": 0.123,
                "Plan Rows": 20,
                "Plans": [
                    {
                        "Node Type": "Index Cond",
                        "Relation Name": "run_events",
                        "Index Name": None,
                        "Actual Total Time": 0.01,
                        "Plan Rows": 1,
                        "Plans": [],
                    }
                ],
            }
        }
    ]
    nodes = bench_mod.plan_nodes(explain)
    assert nodes[0]["node_type"] == "Index Scan"
    assert nodes[0]["relation_name"] == "run_events"
    assert nodes[0]["index_name"] == "ix_run_events_run_seq"
    assert nodes[0]["actual_total_time_ms"] == 0.123
    assert len(nodes) == 2
    assert bench_mod.index_names(explain) == ["ix_run_events_run_seq"]


def test_bench_summarize_latency_marks_target_met_or_missed():
    met = bench_mod.summarize_latency([10.0, 20.0, 30.0], target_ms=200.0)
    assert met["summary"]["p95_ms"] == 30.0
    assert met["target_ms"] == 200.0
    assert met["target_met"] is True

    missed = bench_mod.summarize_latency([10.0, 300.0], target_ms=200.0)
    assert missed["summary"]["p95_ms"] == 300.0
    assert missed["target_met"] is False
