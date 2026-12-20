#!/usr/bin/env python3
"""Seed deterministic runs and events for the M3-T14 100k-event query benchmark.

Creates `--runs` run rows in PostgreSQL and exactly `--events` run_events rows. When
`--heavy-events` is positive, the first run receives that many events (for deep offset vs cursor
comparisons) and the remaining events are distributed evenly across the other runs. Use `--reset`
to truncate `run_events`, `runs` and `schedules` first.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, insert, text

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent_platform.config import Settings  # noqa: E402
from agent_platform.db.models import RunEventRow, RunRow  # noqa: E402

EVENT_TYPES = (
    "run.created",
    "run.queued",
    "run.started",
    "run.heartbeat",
    "run.succeeded",
)
STATUS_CYCLE = (
    "succeeded",
    "succeeded",
    "succeeded",
    "failed",
    "succeeded",
    "succeeded",
    "queued",
    "succeeded",
    "failed",
    "succeeded",
    "timed_out",
    "succeeded",
)
STATUS_VALUES = {"succeeded", "failed", "queued", "timed_out"}


def plan_event_counts(
    total_events: int, runs: int, *, heavy_events: int = 0
) -> list[int]:
    if runs < 1:
        raise ValueError("runs must be >= 1")
    if total_events < 1:
        raise ValueError("events must be >= 1")
    if heavy_events < 0:
        raise ValueError("heavy-events must be >= 0")
    if heavy_events > total_events:
        raise ValueError("heavy-events must be <= events")
    if runs == 1:
        return [total_events]
    if not heavy_events:
        base, extra = divmod(total_events, runs)
        return [base + (1 if index < extra else 0) for index in range(runs)]
    heavy = min(heavy_events, total_events)
    remaining = total_events - heavy
    if remaining <= 0:
        raise ValueError("heavy-events leaves no events for other runs")
    other_runs = runs - 1
    if remaining < other_runs:
        raise ValueError("events must be at least runs when heavy-events is used")
    base, extra = divmod(remaining, other_runs)
    counts = [heavy] + [
        base + (1 if index < extra else 0) for index in range(other_runs)
    ]
    return counts


def status_for_run(index: int) -> str:
    return STATUS_CYCLE[index % len(STATUS_CYCLE)]


def _event_type_for_seq(seq: int, count: int, status: str) -> str:
    if seq == 1:
        return "run.created"
    if seq == 2:
        return "run.queued"
    if seq == count:
        return {
            "succeeded": "run.succeeded",
            "failed": "run.failed",
            "timed_out": "run.timed_out",
            "queued": "run.queued",
            "running": "run.started",
        }.get(status, "run.succeeded")
    if seq == 3:
        return "run.started"
    return "run.heartbeat" if seq % 4 else "run.started"


def seed(
    database_url: str,
    *,
    events: int,
    runs: int,
    heavy_events: int,
    seed_value: int,
    reset: bool,
) -> dict[str, Any]:
    counts = plan_event_counts(events, runs, heavy_events=heavy_events)
    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    base_time = datetime(2026, 1, 1, tzinfo=UTC)
    run_rows: list[dict[str, Any]] = []
    run_started: list[datetime] = []
    for index in range(runs):
        created_at = base_time + timedelta(seconds=index * 7)
        status = status_for_run(index)
        run_id = str(uuid.UUID(int=(seed_value << 64) + index + 1))
        started_at = created_at + timedelta(seconds=1)
        finished_at = created_at + timedelta(seconds=2) if status in {
            "succeeded",
            "failed",
            "timed_out",
        } else None
        run_rows.append(
            {
                "id": run_id,
                "agent_name": "seed-agent",
                "agent_version": "0.1.0",
                "trigger_type": "api",
                "trigger_key": None,
                "schedule_id": None,
                "attempt_token": None,
                "lease_owner": None,
                "lease_expires_at": None,
                "trace_id": None,
                "input": {"message": f"seed-{index}"},
                "request_hash": f"{seed_value:064x}"[:64],
                "idempotency_key": f"seed-{seed_value}-{index:06d}",
                "status": status,
                "attempt": 1 if finished_at is not None else 0,
                "max_attempts": 3,
                "timeout_seconds": 30,
                "available_at": created_at,
                "cancel_requested": False,
                "started_at": started_at if finished_at is not None else None,
                "finished_at": finished_at,
                "heartbeat_at": started_at if finished_at is not None else None,
                "deadline_at": started_at + timedelta(seconds=30)
                if finished_at is not None
                else None,
                "row_version": 1,
                "output": None,
                "error_code": "runner_permanent" if status == "failed" else None,
                "error_message": "seeded failure" if status == "failed" else None,
                "created_at": created_at,
                "updated_at": created_at,
            }
        )
        run_started.append(created_at)

    with engine.begin() as conn:
        if reset:
            conn.execute(
                text(
                    "TRUNCATE TABLE run_events, runs, schedules RESTART IDENTITY CASCADE"
                )
            )
        conn.execute(insert(RunRow), run_rows)
        chunk: list[dict[str, Any]] = []
        total_events_inserted = 0
        for run_index, count in enumerate(counts):
            if count <= 0:
                continue
            run_id = run_rows[run_index]["id"]
            status = run_rows[run_index]["status"]
            created_at = run_started[run_index]
            for seq in range(1, count + 1):
                event_type = _event_type_for_seq(seq, count, status)
                chunk.append(
                    {
                        "id": str(uuid.uuid4()),
                        "run_id": run_id,
                        "seq": seq,
                        "type": event_type,
                        "from_status": None,
                        "to_status": None,
                        "attempt": 1 if seq >= 3 else 0,
                        "code": None,
                        "message": None,
                        "details": {},
                        "created_at": created_at
                        + timedelta(milliseconds=seq * 10),
                    }
                )
                total_events_inserted += 1
                if len(chunk) >= 5000:
                    conn.execute(insert(RunEventRow), chunk)
                    chunk = []
        if chunk:
            conn.execute(insert(RunEventRow), chunk)
    engine.dispose()
    return {
        "runs": runs,
        "events": total_events_inserted,
        "heavy_run_id": run_rows[0]["id"] if runs else None,
        "heavy_events": counts[0],
        "min_events_per_other_run": min(counts[1:]) if len(counts) > 1 else 0,
        "max_events_per_other_run": max(counts[1:]) if len(counts) > 1 else 0,
        "seed": seed_value,
        "status_counts": {
            status: sum(1 for row in run_rows if row["status"] == status)
            for status in sorted(STATUS_VALUES)
        },
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Seed M3 event-query benchmark data")
    parser.add_argument("--database-url", default="")
    parser.add_argument("--events", type=int, default=100_000)
    parser.add_argument("--runs", type=int, default=5_000)
    parser.add_argument("--heavy-events", type=int, default=20_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--reset", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    database_url = (
        args.database_url
        or os.environ.get("DATABASE_URL")
        or Settings.from_env().database_url
    )
    summary = seed(
        database_url,
        events=args.events,
        runs=args.runs,
        heavy_events=args.heavy_events,
        seed_value=args.seed,
        reset=args.reset,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
