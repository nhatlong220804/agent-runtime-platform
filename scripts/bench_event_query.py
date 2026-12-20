#!/usr/bin/env python3
"""Benchmark M3-T14 paginated event history and filtered run list queries.

Runs HTTP requests against a seeded API/PostgreSQL stack for:
- `GET /runs/{id}/events?limit=20` (normal run first page)
- `GET /runs/{id}/events?limit=20&after_seq=5` (cursor page on a normal run)
- `GET /runs/{id}/events?limit=20&offset=...` vs `after_seq=...` on the heavy run
- `GET /runs?status=succeeded&limit=20` and `GET /runs?status=failed&limit=20`

It also captures PostgreSQL `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plans for the equivalent
history, deep-offset, filtered-list and count SQL statements. Raw JSON is written for the report.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent_platform.config import Settings  # noqa: E402

TERMINAL_EVENT_TYPES = {"run.succeeded", "run.failed", "run.timed_out", "run.cancelled"}


def percentile_nearest_rank(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if percentile <= 0:
        return ordered[0]
    if percentile >= 100:
        return ordered[-1]
    rank = math.ceil(percentile / 100.0 * len(ordered))
    index = min(max(rank - 1, 0), len(ordered) - 1)
    return ordered[index]


def summarize_latencies_ms(samples_ms: list[float]) -> dict[str, Any]:
    if not samples_ms:
        return {
            "count": 0,
            "p50_ms": None,
            "p95_ms": None,
            "p99_ms": None,
            "min_ms": None,
            "max_ms": None,
            "mean_ms": None,
        }
    ordered = sorted(samples_ms)
    return {
        "count": len(samples_ms),
        "p50_ms": round(percentile_nearest_rank(ordered, 50) or 0.0, 3),
        "p95_ms": round(percentile_nearest_rank(ordered, 95) or 0.0, 3),
        "p99_ms": round(percentile_nearest_rank(ordered, 99) or 0.0, 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
        "mean_ms": round(sum(ordered) / len(ordered), 3),
    }


def summarize_latency(samples_ms: list[float], *, target_ms: float) -> dict[str, Any]:
    summary = summarize_latencies_ms(samples_ms)
    p95 = summary["p95_ms"]
    return {
        "summary": summary,
        "target_ms": target_ms,
        "target_met": bool(p95 is not None and p95 <= target_ms),
    }


def plan_nodes(explain: Any) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []

    def visit(node: dict[str, Any]) -> None:
        result.append(
            {
                "node_type": node.get("Node Type"),
                "relation_name": node.get("Relation Name"),
                "index_name": node.get("Index Name"),
                "actual_total_time_ms": node.get("Actual Total Time"),
                "plan_rows": node.get("Plan Rows"),
            }
        )
        for child in node.get("Plans") or []:
            if isinstance(child, dict):
                visit(child)

    payload = explain
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError:
            return result
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict) and isinstance(item.get("Plan"), dict):
                visit(item["Plan"])
    elif isinstance(payload, dict) and isinstance(payload.get("Plan"), dict):
        visit(payload["Plan"])
    return result


def index_names(explain: Any) -> list[str]:
    names: list[str] = []
    for node in plan_nodes(explain):
        index_name = node.get("index_name")
        if isinstance(index_name, str) and index_name and index_name not in names:
            names.append(index_name)
    return names


def explain_analyze(conn: Any, sql: str, params: dict[str, Any]) -> dict[str, Any]:
    raw = conn.execute(
        text(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {sql}"), params
    ).scalar_one()
    return {
        "sql": sql,
        "params": params,
        "plan": raw,
        "nodes": plan_nodes(raw),
        "index_names": index_names(raw),
    }


def bench_http(
    base_url: str,
    scenarios: dict[str, list[tuple[str, dict[str, Any]]]],
    *,
    iterations: int,
    target_ms: float,
    client_timeout: float,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    with httpx.Client(
        base_url=base_url.rstrip("/"),
        timeout=httpx.Timeout(client_timeout, connect=5.0),
    ) as client:
        for name, requests in scenarios.items():
            samples: list[float] = []
            errors: list[dict[str, Any]] = []
            for index in range(iterations):
                path, params = requests[index % len(requests)]
                started = time.perf_counter()
                try:
                    resp = client.get(path, params=params)
                except Exception as exc:
                    errors.append({"index": index, "error": repr(exc)})
                    continue
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                if resp.status_code != 200:
                    errors.append(
                        {"index": index, "status": resp.status_code, "body": resp.text[:200]}
                    )
                    continue
                samples.append(elapsed_ms)
            evaluated = summarize_latency(samples, target_ms=target_ms)
            evaluated["errors"] = errors[:20]
            evaluated["error_count"] = len(errors)
            evaluated["raw_samples_ms"] = [round(v, 3) for v in samples]
            results[name] = evaluated
    return results


def collect_db_samples(engine: Any, *, sample_count: int, seed: int) -> dict[str, Any]:
    rng = random.Random(seed)
    with engine.connect() as conn:
        run_rows = conn.execute(
            text("SELECT id, status FROM runs ORDER BY created_at, id")
        ).all()
        if not run_rows:
            raise RuntimeError("no runs found; run scripts/seed_events.py first")
        heavy_row = conn.execute(
            text(
                "SELECT run_id, count(*) AS n FROM run_events GROUP BY run_id "
                "ORDER BY n DESC, run_id ASC LIMIT 1"
            )
        ).one()
        heavy_run_id, heavy_events = heavy_row[0], int(heavy_row[1])
        status_ids: dict[str, list[str]] = {}
        for run_id, status in run_rows:
            status_ids.setdefault(status, []).append(run_id)
        normal_pool = [run_id for run_id, _status in run_rows if run_id != heavy_run_id]
        if normal_pool:
            sample_runs = rng.sample(normal_pool, min(sample_count, len(normal_pool)))
        else:
            sample_runs = [heavy_run_id]
        table_counts = {
            "runs": int(conn.execute(text("SELECT count(*) FROM runs")).scalar_one()),
            "run_events": int(
                conn.execute(text("SELECT count(*) FROM run_events")).scalar_one()
            ),
        }
    return {
        "sample_runs": sample_runs,
        "heavy_run_id": heavy_run_id,
        "heavy_events": heavy_events,
        "status_samples": {
            status: (ids[0] if ids else None) for status, ids in status_ids.items()
        },
        "status_counts": {status: len(ids) for status, ids in status_ids.items()},
        "table_counts": table_counts,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="M3 event/run query benchmark")
    parser.add_argument("--base-url", default="http://127.0.0.1:8001")
    parser.add_argument("--database-url", default="")
    parser.add_argument("--iterations", type=int, default=60)
    parser.add_argument("--sample-runs", type=int, default=20)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--target-ms", type=float, default=200.0)
    parser.add_argument("--client-timeout", type=float, default=30.0)
    parser.add_argument("--environment-note", default="")
    parser.add_argument("--output", default="reports/local/event_query.json")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    database_url = (
        args.database_url
        or os.environ.get("DATABASE_URL")
        or Settings.from_env().database_url
    )
    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    try:
        samples = collect_db_samples(
            engine, sample_count=args.sample_runs, seed=args.seed
        )
        if not samples["sample_runs"]:
            raise SystemExit("no sample runs available")
        normal_runs = samples["sample_runs"]
        heavy_run_id = samples["heavy_run_id"]
        heavy_events = samples["heavy_events"]
        deep_offset = max(0, heavy_events - 21 - 1000) if heavy_events > 1060 else 0
        deep_cursor = deep_offset + 20 if heavy_events > deep_offset + 25 else 0

        scenarios: dict[str, list[tuple[str, dict[str, Any]]]] = {
            "events_first_page": [
                (f"/runs/{run_id}/events", {"limit": 20}) for run_id in normal_runs
            ],
            "events_cursor_page": [
                (f"/runs/{run_id}/events", {"limit": 20, "after_seq": 5})
                for run_id in normal_runs
            ],
            "events_deep_offset": [
                (f"/runs/{heavy_run_id}/events", {"limit": 20, "offset": deep_offset})
            ],
            "events_deep_cursor": [
                (
                    f"/runs/{heavy_run_id}/events",
                    {"limit": 20, "after_seq": deep_cursor},
                )
            ],
            "runs_filtered_succeeded": [
                ("/runs", {"status": "succeeded", "limit": 20})
            ],
            "runs_filtered_failed": [("/runs", {"status": "failed", "limit": 20})],
        }
        if not samples["status_samples"].get("succeeded"):
            scenarios.pop("runs_filtered_succeeded")
        if not samples["status_samples"].get("failed"):
            scenarios.pop("runs_filtered_failed")

        http_results = bench_http(
            args.base_url,
            scenarios,
            iterations=args.iterations,
            target_ms=args.target_ms,
            client_timeout=args.client_timeout,
        )

        plans: dict[str, Any] = {}
        with engine.connect() as conn:
            normal_run_id = normal_runs[0]
            plans["events_first_page"] = explain_analyze(
                conn,
                "SELECT id, run_id, seq, type, from_status, to_status, attempt, code, "
                "message, details, created_at FROM run_events WHERE run_id = :run_id "
                "AND seq > :after_seq ORDER BY seq ASC LIMIT :limit OFFSET :offset",
                {"run_id": normal_run_id, "after_seq": 0, "limit": 20, "offset": 0},
            )
            plans["events_deep_offset"] = explain_analyze(
                conn,
                "SELECT id, run_id, seq, type, from_status, to_status, attempt, code, "
                "message, details, created_at FROM run_events WHERE run_id = :run_id "
                "AND seq > :after_seq ORDER BY seq ASC LIMIT :limit OFFSET :offset",
                {
                    "run_id": heavy_run_id,
                    "after_seq": 0,
                    "limit": 20,
                    "offset": deep_offset,
                },
            )
            plans["events_deep_cursor"] = explain_analyze(
                conn,
                "SELECT id, run_id, seq, type, from_status, to_status, attempt, code, "
                "message, details, created_at FROM run_events WHERE run_id = :run_id "
                "AND seq > :after_seq ORDER BY seq ASC LIMIT :limit OFFSET :offset",
                {
                    "run_id": heavy_run_id,
                    "after_seq": deep_cursor,
                    "limit": 20,
                    "offset": 0,
                },
            )
            plans["runs_filtered_succeeded"] = explain_analyze(
                conn,
                "SELECT id, agent_name, agent_version, status, created_at FROM runs "
                "WHERE status = :status ORDER BY created_at DESC, id DESC "
                "LIMIT :limit OFFSET :offset",
                {"status": "succeeded", "limit": 20, "offset": 0},
            )
            plans["runs_filtered_count"] = explain_analyze(
                conn,
                "SELECT count(*) FROM runs WHERE status = :status",
                {"status": "succeeded"},
            )
    finally:
        engine.dispose()

    payload = {
        "tool": "scripts/bench_event_query.py",
        "finished_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_url": args.base_url,
        "seed": args.seed,
        "iterations": args.iterations,
        "target_ms": args.target_ms,
        "environment_note": args.environment_note,
        "percentile_method": "nearest-rank; raw samples retained",
        "dataset": {
            "runs": samples["table_counts"]["runs"],
            "run_events": samples["table_counts"]["run_events"],
            "heavy_run_id": heavy_run_id,
            "heavy_events": heavy_events,
            "status_counts": samples["status_counts"],
            "sample_runs": len(normal_runs),
            "deep_offset": deep_offset,
            "deep_cursor": deep_cursor,
        },
        "http_latency": http_results,
        "explain_analyze": plans,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summary = {
        name: {
            "p50_ms": value["summary"]["p50_ms"],
            "p95_ms": value["summary"]["p95_ms"],
            "p99_ms": value["summary"]["p99_ms"],
            "target_met": value["target_met"],
            "error_count": value["error_count"],
        }
        for name, value in http_results.items()
    }
    print(json.dumps({"dataset": payload["dataset"], "http_latency": summary}, indent=2))
    print(f"raw JSON written to {output}")


if __name__ == "__main__":
    main()
