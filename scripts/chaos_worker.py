#!/usr/bin/env python3
"""M3-T15 chaos harness: worker kill mid-run and zombie (frozen worker) rejection.

Requires the compose stack to be running with at least two worker containers:

    docker compose -p agent-platform-m3 up -d --scale worker=2

For `worker_kill`, a long EchoRunner run is started, the worker container processing it is
identified from RQ logs and killed with `docker kill`. Another worker's reaper requeues the run
after lease expiry + grace, and a surviving worker's short-TTL retry scheduler takes over delayed
retry dispatch and processes the next attempt. For `zombie`, the processing container is paused
(`docker pause`) until the reaper requeues and another worker succeeds the retry, then unpaused;
the thawed worker finishes its stale attempt and its token-guarded completion is rejected
(`stale_worker_rejected` logged, no terminal event).

Raw timelines are written as JSON. This harness uses wall-clock sleeps (chaos scenario only).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

TERMINAL_EVENT_TYPES = {"run.succeeded", "run.failed", "run.timed_out", "run.cancelled"}
TERMINAL_STATUSES = {"succeeded", "failed", "timed_out", "cancelled"}


def now_epoch_ms() -> float:
    return datetime.now(UTC).timestamp() * 1000.0


def parse_iso_ms(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000.0


def list_events(client: httpx.Client, run_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/runs/{run_id}/events", params={"limit": 100})
    response.raise_for_status()
    return list(response.json()["items"])


def find_event(
    events: list[dict[str, Any]], event_type: str, *, attempt: int | None = None
) -> dict[str, Any] | None:
    for event in events:
        if event["type"] == event_type and (
            attempt is None or event.get("attempt") == attempt
        ):
            return event
    return None


def recovery_seconds(start_epoch_ms: float, events: list[dict[str, Any]]) -> float:
    recovered = find_event(events, "run.recovered")
    if recovered is None:
        raise ValueError("missing run.recovered event")
    return (parse_iso_ms(recovered["created_at"]) - start_epoch_ms) / 1000.0


def zombie_immunity_check(
    events: list[dict[str, Any]],
    *,
    final_status: str,
    final_attempt: int,
    expected_terminal: str = "run.succeeded",
) -> dict[str, Any]:
    terminal = [e for e in events if e["type"] in TERMINAL_EVENT_TYPES]
    started_attempts = [e.get("attempt") for e in events if e["type"] == "run.started"]
    recovered = find_event(events, "run.recovered")
    retry = find_event(events, "run.retry_scheduled")
    checks = {
        "final_status_succeeded": final_status == "succeeded",
        "final_attempt_at_least_two": final_attempt >= 2,
        "single_terminal_event": len(terminal) == 1,
        "terminal_type_expected": bool(
            terminal and terminal[0]["type"] == expected_terminal
        ),
        "terminal_belongs_to_latest_attempt": bool(
            terminal and terminal[0].get("attempt") == final_attempt
        ),
        "no_terminal_for_stale_attempt": all(
            e.get("attempt") != 1 for e in terminal
        ),
        "stale_attempt_recovered": bool(
            recovered
            and recovered.get("attempt") == 1
            and recovered.get("code") == "lease_expired"
        ),
        "retry_scheduled_after_recovery": bool(
            retry and retry.get("attempt") == 1
        ),
        "attempts_incremented": started_attempts[:2] == [1, 2],
    }
    return {
        "ok": all(checks.values()),
        "checks": checks,
        "started_attempts": started_attempts,
        "terminal_events": [
            {"type": e["type"], "attempt": e.get("attempt")} for e in terminal
        ],
    }


def docker(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )


def worker_containers(project: str) -> list[str]:
    result = docker(
        "ps",
        "--filter",
        f"label=com.docker.compose.project={project}",
        "--filter",
        "label=com.docker.compose.service=worker",
        "--format",
        "{{.Names}}",
    )
    if result.returncode != 0:
        raise RuntimeError(f"docker ps failed: {result.stderr}")
    return sorted(line.strip() for line in result.stdout.splitlines() if line.strip())


def container_logs(name: str, tail: int | None = 600) -> str:
    command = ["logs"]
    if tail is not None:
        command.extend(["--tail", str(tail)])
    command.append(name)
    result = docker(*command)
    return (result.stdout or "") + (result.stderr or "")


def container_status(name: str) -> str:
    result = docker("inspect", "--format", "{{.State.Status}}", name)
    return result.stdout.strip() if result.returncode == 0 else "missing"


def find_worker_for_run(containers: list[str], run_id: str, timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        matches = [name for name in containers if run_id in container_logs(name)]
        if matches:
            return matches[0]
        time.sleep(0.05)
    raise RuntimeError(f"could not identify worker container processing run {run_id}")


def wait_for_state(
    client: httpx.Client,
    run_id: str,
    predicate: Any,
    *,
    timeout: float,
    interval: float = 0.2,
    description: str = "condition",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    deadline = time.monotonic() + timeout
    last_run: dict[str, Any] = {}
    last_events: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        run = client.get(f"/runs/{run_id}").json()
        events = list_events(client, run_id)
        last_run, last_events = run, events
        if predicate(run, events):
            return run, events
        time.sleep(interval)
    raise TimeoutError(
        f"timed out waiting for {description}: status={last_run.get('status')} "
        f"attempt={last_run.get('attempt')} events={[e['type'] for e in last_events]}"
    )


def create_long_run(client: httpx.Client, args: argparse.Namespace, label: str) -> dict[str, Any]:
    key = f"chaos-{label}-{uuid.uuid4().hex[:10]}"
    response = client.post(
        "/runs",
        json={
            "agent_name": "echo",
            "agent_version": "0.1.0",
            "input": {
                "message": f"chaos-{label}-{uuid.uuid4().hex[:8]}",
                "work_seconds": args.work_seconds,
            },
            "timeout_seconds": args.timeout_seconds,
            "max_attempts": 3,
        },
        headers={"Idempotency-Key": key},
    )
    if response.status_code != 201:
        raise RuntimeError(f"POST /runs failed: {response.status_code} {response.text[:200]}")
    return response.json()


def wait_until_running_and_find_worker(
    client: httpx.Client, run_id: str, containers: list[str], args: argparse.Namespace
) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    run, events = wait_for_state(
        client,
        run_id,
        lambda r, e: r["status"] == "running"
        and r["attempt"] == 1
        and find_event(e, "run.started", attempt=1) is not None,
        timeout=15.0,
        description="attempt 1 running",
    )
    target = find_worker_for_run(containers, run_id)
    return run, events, target


def scenario_worker_kill(
    args: argparse.Namespace, client: httpx.Client, containers: list[str]
) -> dict[str, Any]:
    run = create_long_run(client, args, "kill")
    run, _, target = wait_until_running_and_find_worker(
        client, run["id"], containers, args
    )
    kill_epoch_ms = now_epoch_ms()
    kill_result = docker("kill", target)
    if kill_result.returncode != 0:
        raise RuntimeError(f"docker kill {target} failed: {kill_result.stderr}")
    killed_status = container_status(target)
    post_kill = client.get(f"/runs/{run['id']}").json()
    timeline: dict[str, Any] = {
        "scenario": "worker_kill",
        "run_id": run["id"],
        "work_seconds": args.work_seconds,
        "target_worker_container": target,
        "kill_epoch_ms": kill_epoch_ms,
        "killed_container_status": killed_status,
        "post_kill_run": {
            "status": post_kill.get("status"),
            "attempt": post_kill.get("attempt"),
        },
    }
    try:
        final_run, final_events = wait_for_state(
            client,
            run["id"],
            lambda r, e: r["status"] in TERMINAL_STATUSES,
            timeout=args.run_timeout_seconds,
            description="terminal run after worker kill",
        )
        requeue_event = find_event(final_events, "run.recovered")
        recovery = recovery_seconds(kill_epoch_ms, final_events)
        immunity = zombie_immunity_check(
            final_events,
            final_status=final_run["status"],
            final_attempt=final_run["attempt"],
        )
        checks = {
            "killed_container_exited": killed_status in {"exited", "dead"},
            "post_kill_not_terminal": post_kill.get("status") not in TERMINAL_STATUSES,
            "recovery_event_present": requeue_event is not None,
            "recovery_target_met": recovery <= args.recovery_target_seconds,
            "zombie_immunity": immunity["ok"],
            "final_succeeded_attempt_2": final_run["status"] == "succeeded"
            and final_run["attempt"] >= 2,
        }
        timeline.update(
            {
                "requeue_event": requeue_event,
                "requeue_epoch_ms": (
                    parse_iso_ms(requeue_event["created_at"])
                    if requeue_event is not None
                    else None
                ),
                "recovery_seconds": round(recovery, 3),
                "recovery_target_seconds": args.recovery_target_seconds,
                "recovery_target_met": recovery <= args.recovery_target_seconds,
                "final_run": {
                    "status": final_run.get("status"),
                    "attempt": final_run.get("attempt"),
                    "started_at": final_run.get("started_at"),
                    "finished_at": final_run.get("finished_at"),
                },
                "zombie_immunity": immunity,
                "events": final_events,
                "checks": checks,
                "passed": all(checks.values()),
            }
        )
    finally:
        restart = docker("start", target)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and container_status(target) != "running":
            time.sleep(0.2)
        timeline["restarted_container"] = {
            "name": target,
            "returncode": restart.returncode,
            "status": container_status(target),
        }
    return timeline


def wait_for_stale_log(name: str, run_id: str, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        logs = container_logs(name, tail=800)
        matches = [
            line
            for line in logs.splitlines()
            if "stale_worker_rejected" in line and run_id in line
        ]
        if matches:
            line = matches[-1]
            parsed: dict[str, Any] | None = None
            start = line.find("{")
            if start >= 0:
                try:
                    parsed = json.loads(line[start:])
                except json.JSONDecodeError:
                    parsed = None
            return {"observed": True, "raw": line[-1000:], "parsed": parsed}
        time.sleep(0.2)
    return {"observed": False, "raw": None, "parsed": None}


def scenario_zombie(
    args: argparse.Namespace, client: httpx.Client, containers: list[str]
) -> dict[str, Any]:
    run = create_long_run(client, args, "zombie")
    run, _, target = wait_until_running_and_find_worker(
        client, run["id"], containers, args
    )
    freeze_epoch_ms = now_epoch_ms()
    pause = docker("pause", target)
    if pause.returncode != 0:
        raise RuntimeError(f"docker pause {target} failed: {pause.stderr}")
    paused_status = container_status(target)
    timeline: dict[str, Any] = {
        "scenario": "zombie_freeze",
        "run_id": run["id"],
        "work_seconds": args.work_seconds,
        "target_worker_container": target,
        "freeze_epoch_ms": freeze_epoch_ms,
        "paused_container_status": paused_status,
    }
    paused = True
    try:
        final_run, events_before_thaw = wait_for_state(
            client,
            run["id"],
            lambda r, e: r["status"] in TERMINAL_STATUSES,
            timeout=args.run_timeout_seconds,
            description="terminal run while zombie is paused",
        )
        requeue_event = find_event(events_before_thaw, "run.recovered")
        recovery = recovery_seconds(freeze_epoch_ms, events_before_thaw)
        immunity_before = zombie_immunity_check(
            events_before_thaw,
            final_status=final_run["status"],
            final_attempt=final_run["attempt"],
        )
        thaw_epoch_ms = now_epoch_ms()
        unpause = docker("unpause", target)
        paused = False
        stale_log = wait_for_stale_log(target, run["id"], args.zombie_log_timeout)
        time.sleep(args.post_thaw_settle_seconds)
        final_after = client.get(f"/runs/{run['id']}").json()
        events_after = list_events(client, run["id"])
        immunity_after = zombie_immunity_check(
            events_after,
            final_status=final_after["status"],
            final_attempt=final_after["attempt"],
        )
        checks = {
            "paused_container_paused": paused_status == "paused",
            "recovery_event_present": requeue_event is not None,
            "recovery_target_met": recovery <= args.recovery_target_seconds,
            "terminal_before_thaw_attempt_2": final_run["status"] == "succeeded"
            and final_run["attempt"] >= 2,
            "immunity_before_thaw": immunity_before["ok"],
            "unpaused": unpause.returncode == 0,
            "stale_worker_rejected_logged": stale_log["observed"],
            "no_terminal_after_zombie_finish": immunity_after["ok"],
            "final_still_succeeded_attempt_2": final_after["status"] == "succeeded"
            and final_after["attempt"] == final_run["attempt"],
            "events_unchanged_after_thaw": events_after == events_before_thaw,
        }
        timeline.update(
            {
                "requeue_event": requeue_event,
                "requeue_epoch_ms": (
                    parse_iso_ms(requeue_event["created_at"])
                    if requeue_event is not None
                    else None
                ),
                "recovery_seconds": round(recovery, 3),
                "recovery_target_seconds": args.recovery_target_seconds,
                "recovery_target_met": recovery <= args.recovery_target_seconds,
                "thaw_epoch_ms": thaw_epoch_ms,
                "terminal_before_thaw": {
                    "status": final_run.get("status"),
                    "attempt": final_run.get("attempt"),
                    "finished_at": final_run.get("finished_at"),
                },
                "zombie_stale_log": stale_log,
                "immunity_before_thaw": immunity_before,
                "immunity_after_thaw": immunity_after,
                "events_before_thaw": events_before_thaw,
                "events_after_thaw": events_after,
                "final_run": {
                    "status": final_after.get("status"),
                    "attempt": final_after.get("attempt"),
                    "finished_at": final_after.get("finished_at"),
                },
                "checks": checks,
                "passed": all(checks.values()),
            }
        )
    finally:
        if paused:
            docker("unpause", target)
        timeline["final_container_status"] = container_status(target)
    return timeline


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="M3 worker-kill and zombie chaos harness")
    parser.add_argument("--project", default="agent-platform-m3")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--work-seconds", type=float, default=10.0)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument("--recovery-target-seconds", type=float, default=60.0)
    parser.add_argument("--run-timeout-seconds", type=float, default=180.0)
    parser.add_argument("--zombie-log-timeout", type=float, default=45.0)
    parser.add_argument("--post-thaw-settle-seconds", type=float, default=1.0)
    parser.add_argument("--scenario", choices=["both", "kill", "zombie"], default="both")
    parser.add_argument("--environment-note", default="")
    parser.add_argument("--output", default="reports/local/chaos-worker.json")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    containers = worker_containers(args.project)
    if len(containers) < 2:
        raise SystemExit(
            f"need at least two worker containers in project {args.project}, found {containers}; "
            f"run: docker compose -p {args.project} up -d --scale worker=2"
        )
    results: dict[str, Any] = {}
    with httpx.Client(
        base_url=args.base_url.rstrip("/"),
        timeout=httpx.Timeout(30.0, connect=5.0),
    ) as client:
        if args.scenario in {"both", "kill"}:
            results["worker_kill"] = scenario_worker_kill(args, client, containers)
        if args.scenario in {"both", "zombie"}:
            results["zombie_freeze"] = scenario_zombie(args, client, containers)
    payload = {
        "tool": "scripts/chaos_worker.py",
        "finished_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "project": args.project,
        "base_url": args.base_url,
        "worker_containers": containers,
        "work_seconds": args.work_seconds,
        "recovery_target_seconds": args.recovery_target_seconds,
        "environment_note": args.environment_note,
        "results": results,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summary = {
        name: {
            "passed": value.get("passed"),
            "recovery_seconds": value.get("recovery_seconds"),
            "recovery_target_met": value.get("recovery_target_met"),
            "checks": value.get("checks"),
        }
        for name, value in results.items()
    }
    print(json.dumps(summary, indent=2))
    print(f"raw JSON written to {output}")
    if not all(value.get("passed") for value in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
