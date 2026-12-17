"""Compose smoke test: health ready, create a run, replay idempotency, wait for success.

Usage: API_BASE_URL=http://localhost:8000 python scripts/smoke.py
Exit code 0 only when the run reaches `succeeded`.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")
TERMINAL = {"succeeded", "failed", "timed_out", "cancelled"}


def request(method: str, path: str, body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        return exc.code, (json.loads(raw) if raw else {})


def main() -> int:
    status, body = request("GET", "/health/live")
    if status != 200:
        print("live check failed:", status, body)
        return 1

    ready = False
    for _ in range(30):
        status, body = request("GET", "/health/ready")
        if status == 200:
            ready = True
            break
        time.sleep(1)
    if not ready:
        print("ready check failed:", body)
        return 1
    print("health ok:", body)

    key = f"smoke-{uuid.uuid4()}"
    payload = {
        "agent_name": "echo",
        "agent_version": "0.1.0",
        "input": {"message": "smoke"},
        "timeout_seconds": 10,
        "max_attempts": 1,
    }
    status, run = request("POST", "/runs", payload, {"Idempotency-Key": key})
    if status != 201:
        print("create failed:", status, run)
        return 1
    run_id = run["id"]

    status, replay = request("POST", "/runs", payload, {"Idempotency-Key": key})
    if status != 200 or replay.get("id") != run_id:
        print("idempotent replay check failed:", status, replay)
        return 1
    print("created + idempotent replay ok:", run_id)

    deadline = time.time() + 30
    current: dict = {}
    while time.time() < deadline:
        _, current = request("GET", f"/runs/{run_id}")
        if current.get("status") in TERMINAL:
            break
        time.sleep(0.5)
    else:
        print("timed out waiting for run to finish")
        return 1

    print(json.dumps({k: current.get(k) for k in ("id", "status", "attempt", "output")}, indent=2))
    if current.get("status") != "succeeded":
        print("run did not succeed:", current)
        return 1

    status, events = request("GET", f"/runs/{run_id}/events?limit=100")
    if status != 200:
        print("events fetch failed:", status, events)
        return 1
    items = events.get("items", [])
    seqs = [e["seq"] for e in items]
    if seqs != sorted(seqs) or not any(e["type"] == "run.succeeded" for e in items):
        print("event history check failed:", items)
        return 1
    print("events ok:", [e["type"] for e in items])
    print("smoke: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
