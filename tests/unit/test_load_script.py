from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "load_test.py"


def load_module():
    spec = importlib.util.spec_from_file_location("load_test_script", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


load = load_module()


def test_percentile_nearest_rank_is_deterministic():
    values = [4.0, 1.0, 3.0, 2.0, 100.0]
    assert load.percentile_nearest_rank(values, 50) == 3.0
    assert load.percentile_nearest_rank(values, 95) == 100.0
    assert load.percentile_nearest_rank(values, 99) == 100.0
    assert load.percentile_nearest_rank(values, 0) == 1.0
    assert load.percentile_nearest_rank(values, 100) == 100.0
    assert load.percentile_nearest_rank([], 50) is None


def test_summarize_latencies_ms_reports_percentiles_and_empty():
    summary = load.summarize_latencies_ms([1.0, 2.0, 3.0, 4.0])
    assert summary == {
        "count": 4,
        "p50_ms": 2.0,
        "p95_ms": 4.0,
        "p99_ms": 4.0,
        "min_ms": 1.0,
        "max_ms": 4.0,
        "mean_ms": 2.5,
    }
    empty = load.summarize_latencies_ms([])
    assert empty["count"] == 0
    assert empty["p50_ms"] is None and empty["p95_ms"] is None


def test_summarize_seconds_reports_queue_and_e2e_percentiles():
    summary = load.summarize_seconds([0.1, 0.2, 0.3])
    assert summary["count"] == 3
    assert summary["p50"] == 0.2 and summary["p95"] == 0.3
    assert summary["mean"] == 0.2
    assert load.summarize_seconds([])["p50"] is None


def test_seeded_message_is_deterministic_and_index_sensitive():
    first = load.seeded_message(42, 0)
    assert first == load.seeded_message(42, 0)
    assert first != load.seeded_message(42, 1)
    assert first != load.seeded_message(43, 0)
    assert first.startswith("load seed=42 index=0 token=")
    assert len(first) < 2000


def test_parse_iso_accepts_api_utc_timestamps():
    parsed = load.parse_iso("2026-01-01T09:00:00.250000Z")
    import datetime as dt

    expected = dt.datetime(2026, 1, 1, 9, 0, 0, 250000, tzinfo=dt.UTC).timestamp()
    assert parsed == expected
