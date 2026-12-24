"""Compose smoke test: health ready, create a run, replay idempotency, wait for success.

Usage: API_BASE_URL=http://localhost:8000 python scripts/smoke.py
Exit code 0 only when the run reaches `succeeded`.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid

BASE = os.environ.get("API_BASE_URL", "http://localhost:8000").rstrip("/")
TERMINAL = {"succeeded", "failed", "timed_out", "cancelled"}
CONSOLE_FORBIDDEN = (
    ("postgres connection string", re.compile(r"postgres(?:ql)?://", re.IGNORECASE)),
    ("redis connection string", re.compile(r"redis://", re.IGNORECASE)),
    ("compose database credential", re.compile(r"agent:agent@")),
    ("test runtime token literal", re.compile(r"runtime-token")),
    ("console token env key", re.compile(r"CONSOLE_API_TOKEN")),
)


def _fetch_text(url: str, timeout: float = 10.0) -> tuple[int, str]:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8")


def check_console(
    console_url: str,
    *,
    api_base: str = "/api",
    fetch=_fetch_text,
) -> list[str]:
    """Verify the static console service, runtime config, bundle and API proxy."""
    base = console_url.rstrip("/")
    failures: list[str] = []

    def get(path: str) -> tuple[int, str] | None:
        try:
            status, body = fetch(base + path)
        except Exception as exc:  # noqa: BLE001 - report any network/HTTP failure
            failures.append(f"console unreachable at {path}: {exc}")
            return None
        if status != 200:
            failures.append(f"console {path} returned HTTP {status}")
        return status, body

    health = get("/healthz")
    if health is not None and health[1].strip() != "ok":
        failures.append("console /healthz did not return ok")

    index = get("/")
    html = index[1] if index is not None else ""
    if index is not None:
        if 'id="root"' not in html or "/config.js" not in html:
            failures.append("console index is missing the root element or config.js")
    asset_match = re.search(r'src="(/assets/[^"]+\.js)"', html)
    if index is not None and asset_match is None:
        failures.append("console index has no built JS asset")

    config = get("/config.js")
    if config is not None:
        body = config[1]
        if "window.__CONSOLE_CONFIG__" not in body:
            failures.append("console config.js is missing window.__CONSOLE_CONFIG__")
        if f'apiBaseUrl: "{api_base}"' not in body:
            failures.append(f"console config.js apiBaseUrl is not {api_base!r}")
        if 'apiToken: ""' not in body:
            failures.append("console config.js apiToken is not empty by default")

    proxied = get("/api/health/live")
    if proxied is not None and proxied[0] == 200:
        try:
            if json.loads(proxied[1]).get("status") != "ok":
                failures.append("console API proxy did not return status ok")
        except json.JSONDecodeError:
            failures.append("console API proxy returned non-JSON")

    bundle_text = ""
    if asset_match is not None:
        bundle = get(asset_match.group(1))
        if bundle is not None:
            bundle_text = bundle[1]
    combined = (config[1] if config is not None else "") + "\n" + bundle_text
    for label, pattern in CONSOLE_FORBIDDEN:
        if pattern.search(combined):
            failures.append(f"console bundle/config contains {label}")
    return failures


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
    console_url = os.environ.get("CONSOLE_BASE_URL")
    if console_url:
        failures = check_console(console_url)
        if failures:
            for failure in failures:
                print("console smoke failure:", failure)
            return 1
        print("console smoke: ok", console_url)
    print("smoke: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
