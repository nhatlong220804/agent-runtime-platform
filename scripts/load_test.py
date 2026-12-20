#!/usr/bin/env python3
"""Load test harness for M3-T13.

For each concurrency level the harness bursts N concurrent `POST /runs` requests (EchoRunner
fixture with a recorded `--work-seconds`), waits for completion by consuming each run's SSE
stream until its terminal event (no fixed sleeps in the harness), and runs back-to-back
`GET /runs` and `GET /runs/{id}` probes while the runs are in flight. It computes latency
percentiles, queue wait (`run.started` event timestamp - run `created_at`) and end-to-end
(`terminal event timestamp - run created_at`) from server timestamps, and writes raw JSON.

Not part of PR CI; run against a controlled stack (compose or local API + worker).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import time
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

TERMINAL_EVENT_TYPES = {
    "run.succeeded",
    "run.failed",
    "run.timed_out",
    "run.cancelled",
}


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


def _summarize(samples: list[float], suffix: str) -> dict[str, Any]:
    if not samples:
        return {
            "count": 0,
            f"p50{suffix}": None,
            f"p95{suffix}": None,
            f"p99{suffix}": None,
            f"min{suffix}": None,
            f"max{suffix}": None,
            f"mean{suffix}": None,
        }
    ordered = sorted(samples)
    return {
        "count": len(samples),
        f"p50{suffix}": round(percentile_nearest_rank(ordered, 50) or 0.0, 4),
        f"p95{suffix}": round(percentile_nearest_rank(ordered, 95) or 0.0, 4),
        f"p99{suffix}": round(percentile_nearest_rank(ordered, 99) or 0.0, 4),
        f"min{suffix}": round(ordered[0], 4),
        f"max{suffix}": round(ordered[-1], 4),
        f"mean{suffix}": round(sum(ordered) / len(ordered), 4),
    }


def summarize_latencies_ms(samples_ms: list[float]) -> dict[str, Any]:
    return _summarize(samples_ms, "_ms")


def summarize_seconds(samples_seconds: list[float]) -> dict[str, Any]:
    return _summarize(samples_seconds, "")


def seeded_message(seed: int, index: int) -> str:
    rng = random.Random(seed * 1_000_003 + index)
    token = f"{rng.getrandbits(64):016x}"
    return f"load seed={seed} index={index} token={token}"


def parse_iso(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


async def warmup_run(client: httpx.AsyncClient, args: argparse.Namespace, index: int) -> None:
    key = f"warmup-{uuid.uuid4().hex[:10]}-{index}"
    payload = {
        "agent_name": "echo",
        "agent_version": "0.1.0",
        "input": {
            "message": seeded_message(args.seed, 1_000_000 + index),
            "work_seconds": args.work_seconds,
        },
        "timeout_seconds": args.run_timeout_seconds,
        "max_attempts": 1,
    }
    resp = await client.post("/runs", json=payload, headers={"Idempotency-Key": key})
    if resp.status_code != 201:
        raise RuntimeError(f"warmup POST /runs failed: {resp.status_code} {resp.text[:200]}")
    run_id = resp.json()["id"]
    async with client.stream(
        "GET", f"/runs/{run_id}/events/stream", headers={"Last-Event-ID": "0"}
    ) as stream:
        if stream.status_code != 200:
            raise RuntimeError(f"warmup SSE failed: {stream.status_code}")
        async for line in stream.aiter_lines():
            if line.startswith("data: "):
                event = json.loads(line[6:])
                if event.get("type") in TERMINAL_EVENT_TYPES:
                    return


async def run_level(
    args: argparse.Namespace,
    *,
    concurrency: int,
    runs: int,
    level_index: int,
) -> dict[str, Any]:
    latency_samples_ms: dict[str, list[float]] = {
        "POST /runs": [],
        "GET /runs": [],
        "GET /runs/{id}": [],
    }
    timing_samples_s: dict[str, list[float]] = {"queue_wait": [], "e2e": []}
    outcomes: Counter[str] = Counter()
    errors: list[dict[str, Any]] = []
    created_ids: list[str] = []
    counters = {"http_requests": 0, "http_errors": 0}
    first_id = asyncio.Event()
    done = asyncio.Event()
    run_token = uuid.uuid4().hex[:8]
    get_cursor = {"index": 0}

    limits = httpx.Limits(
        max_connections=max(concurrency * 3, 50),
        max_keepalive_connections=max(concurrency * 2, 20),
    )
    timeout = httpx.Timeout(args.client_timeout, connect=5.0)
    async with httpx.AsyncClient(
        base_url=args.base_url.rstrip("/"), timeout=timeout, limits=limits
    ) as client:
        async def create_and_wait(index: int) -> None:
            payload = {
                "agent_name": "echo",
                "agent_version": "0.1.0",
                "input": {
                    "message": seeded_message(args.seed, index),
                    "work_seconds": args.work_seconds,
                },
                "timeout_seconds": args.run_timeout_seconds,
                "max_attempts": 1,
            }
            key = f"load-{run_token}-{index}"
            started = time.perf_counter()
            try:
                resp = await client.post(
                    "/runs", json=payload, headers={"Idempotency-Key": key}
                )
            except Exception as exc:  # connection/timeout error
                counters["http_requests"] += 1
                counters["http_errors"] += 1
                errors.append({"stage": "post", "index": index, "error": repr(exc)})
                return
            counters["http_requests"] += 1
            latency_samples_ms["POST /runs"].append((time.perf_counter() - started) * 1000.0)
            if resp.status_code != 201:
                counters["http_errors"] += 1
                errors.append(
                    {
                        "stage": "post",
                        "index": index,
                        "status": resp.status_code,
                        "body": resp.text[:200],
                    }
                )
                return
            body = resp.json()
            run_id = body["id"]
            created_at = parse_iso(body["created_at"])
            created_ids.append(run_id)
            first_id.set()

            started_event_at: float | None = None
            finished_at: float | None = None
            terminal_type: str | None = None
            try:
                async with client.stream(
                    "GET",
                    f"/runs/{run_id}/events/stream",
                    headers={"Last-Event-ID": "0"},
                ) as stream:
                    counters["http_requests"] += 1
                    if stream.status_code != 200:
                        counters["http_errors"] += 1
                        errors.append(
                            {
                                "stage": "sse",
                                "index": index,
                                "run_id": run_id,
                                "status": stream.status_code,
                            }
                        )
                        return
                    async for line in stream.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        event = json.loads(line[6:])
                        event_type = event.get("type")
                        if event_type == "run.started" and started_event_at is None:
                            started_event_at = parse_iso(event["created_at"])
                        if event_type in TERMINAL_EVENT_TYPES:
                            terminal_type = event_type
                            finished_at = parse_iso(event["created_at"])
                            break
            except Exception as exc:
                counters["http_errors"] += 1
                errors.append(
                    {"stage": "sse", "index": index, "run_id": run_id, "error": repr(exc)}
                )
                return
            if terminal_type is None or finished_at is None:
                counters["http_errors"] += 1
                errors.append(
                    {
                        "stage": "sse",
                        "index": index,
                        "run_id": run_id,
                        "error": "no terminal event",
                    }
                )
                return
            outcomes[terminal_type] += 1
            if started_event_at is not None:
                timing_samples_s["queue_wait"].append(
                    max(0.0, started_event_at - created_at)
                )
            timing_samples_s["e2e"].append(max(0.0, finished_at - created_at))

        async def list_probe() -> None:
            while not done.is_set():
                started = time.perf_counter()
                try:
                    resp = await client.get("/runs", params={"limit": 20})
                except Exception as exc:
                    counters["http_requests"] += 1
                    counters["http_errors"] += 1
                    errors.append({"stage": "probe_list", "error": repr(exc)})
                    continue
                counters["http_requests"] += 1
                latency_samples_ms["GET /runs"].append(
                    (time.perf_counter() - started) * 1000.0
                )
                if resp.status_code != 200:
                    counters["http_errors"] += 1
                    errors.append({"stage": "probe_list", "status": resp.status_code})

        async def get_probe() -> None:
            await first_id.wait()
            while not done.is_set():
                if not created_ids:
                    break
                target = created_ids[get_cursor["index"] % len(created_ids)]
                get_cursor["index"] += 1
                started = time.perf_counter()
                try:
                    resp = await client.get(f"/runs/{target}")
                except Exception as exc:
                    counters["http_requests"] += 1
                    counters["http_errors"] += 1
                    errors.append({"stage": "probe_get", "error": repr(exc)})
                    continue
                counters["http_requests"] += 1
                latency_samples_ms["GET /runs/{id}"].append(
                    (time.perf_counter() - started) * 1000.0
                )
                if resp.status_code != 200:
                    counters["http_errors"] += 1
                    errors.append(
                        {"stage": "probe_get", "status": resp.status_code, "run_id": target}
                    )

        probes = [asyncio.create_task(list_probe()), asyncio.create_task(get_probe())]
        tasks = [asyncio.create_task(create_and_wait(i)) for i in range(runs)]
        started_wall = time.monotonic()
        try:
            await asyncio.gather(*tasks)
            duration_seconds = time.monotonic() - started_wall
        finally:
            done.set()
            first_id.set()
            await asyncio.gather(*probes, return_exceptions=True)

    http_requests = counters["http_requests"]
    http_errors = counters["http_errors"]
    return {
        "concurrency": concurrency,
        "runs": runs,
        "duration_seconds": round(duration_seconds, 3),
        "throughput_runs_per_second": round(runs / duration_seconds, 3)
        if duration_seconds > 0
        else None,
        "http_requests": http_requests,
        "http_error_count": http_errors,
        "http_error_rate": round(http_errors / http_requests, 6) if http_requests else 0.0,
        "latency_ms": {
            endpoint: summarize_latencies_ms(samples)
            for endpoint, samples in latency_samples_ms.items()
        },
        "queue_wait_seconds": summarize_seconds(timing_samples_s["queue_wait"]),
        "e2e_run_seconds": summarize_seconds(timing_samples_s["e2e"]),
        "outcomes": dict(sorted(outcomes.items())),
        "errors": errors[:50],
        "raw_samples_ms": {
            endpoint: [round(value, 3) for value in samples]
            for endpoint, samples in latency_samples_ms.items()
        },
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="M3 load test harness")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument(
        "--concurrency",
        default="30,50",
        help="comma-separated concurrency levels (runs launched together per level)",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=0,
        help="runs per level; 0 means use the concurrency value for each level",
    )
    parser.add_argument("--work-seconds", type=float, default=0.25)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--run-timeout-seconds", type=int, default=60)
    parser.add_argument("--client-timeout", type=float, default=120.0)
    parser.add_argument("--environment-note", default="")
    parser.add_argument("--output", default="reports/local/load_test.json")
    return parser.parse_args(argv)


async def async_main(args: argparse.Namespace) -> dict[str, Any]:
    if not (0.0 <= args.work_seconds <= 30.0):
        raise SystemExit("--work-seconds must be between 0 and 30")
    levels = [int(part) for part in args.concurrency.split(",") if part.strip()]
    if not levels or any(level < 1 for level in levels):
        raise SystemExit("--concurrency must be positive comma-separated integers")
    started_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    limits = httpx.Limits(
        max_connections=max(max(levels) * 3, 50),
        max_keepalive_connections=max(max(levels) * 2, 20),
    )
    timeout = httpx.Timeout(args.client_timeout, connect=5.0)
    async with httpx.AsyncClient(
        base_url=args.base_url.rstrip("/"), timeout=timeout, limits=limits
    ) as client:
        for index in range(args.warmup):
            await warmup_run(client, args, index)

    results = []
    for index, concurrency in enumerate(levels):
        runs = args.runs if args.runs > 0 else concurrency
        result = await run_level(
            args,
            concurrency=concurrency,
            runs=runs,
            level_index=index,
        )
        results.append(result)
        print(
            json.dumps(
                {
                    "concurrency": concurrency,
                    "runs": runs,
                    "duration_seconds": result["duration_seconds"],
                    "http_error_rate": result["http_error_rate"],
                    "latency_ms": result["latency_ms"],
                    "queue_wait_seconds": result["queue_wait_seconds"],
                    "e2e_run_seconds": result["e2e_run_seconds"],
                    "outcomes": result["outcomes"],
                },
                indent=2,
            )
        )
    payload = {
        "tool": "scripts/load_test.py",
        "started_at": started_at,
        "finished_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "base_url": args.base_url,
        "seed": args.seed,
        "work_seconds": args.work_seconds,
        "warmup_runs": args.warmup,
        "run_timeout_seconds": args.run_timeout_seconds,
        "environment_note": args.environment_note,
        "percentile_method": "nearest-rank, linear samples retained in raw_samples_ms",
        "results": results,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"raw JSON written to {output}")
    return payload


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    asyncio.run(async_main(args))


if __name__ == "__main__":
    main()
