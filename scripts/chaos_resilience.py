#!/usr/bin/env python3
"""M3-T16 chaos harness: Redis restart, duplicate scheduler, DB outage readiness, poison run.

Runs against a compose stack (default project agent-platform-m3) with at least two worker
containers (``--scale worker=2``) and reconciles enabled on the workers:

- ``redis_restart``: pause workers, create queued runs, crash/restart Redis, unpause workers,
  and verify recovery. With a lossy Redis (no persistence) the queued jobs are lost and the
  reconciler must re-enqueue every run exactly once (attempt 1) after the age threshold; with
  Redis AOF persistence (compose default from M6) the queued jobs survive the restart and the
  workers must run each run exactly once (attempt 1) with no duplicates. Captures readiness
  503 during the outage.
- ``duplicate_scheduler``: create a due cron schedule while two worker scheduler instances are
  active and verify exactly one run is created for the slot.
- ``db_outage``: stop PostgreSQL, verify ``/health/ready`` returns 503 with database error and
  ``/health/live`` stays 200, restart PostgreSQL, verify readiness recovers and a new run succeeds.
- ``poison``: a run whose worker is killed on attempt 1 and again on attempt 2; after
  ``max_attempts=2`` the reaper must fail the run with ``lease_expired`` and never start attempt 3.

Raw timelines/checks are written as JSON. This harness uses wall-clock polling (chaos only).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import traceback
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

TERMINAL_STATUSES = {"succeeded", "failed", "timed_out", "cancelled"}
TERMINAL_EVENT_TYPES = {"run.succeeded", "run.failed", "run.timed_out", "run.cancelled"}


def redis_restart_recovery_valid(
    *,
    jobs_lost: bool,
    jobs_preserved: bool,
    reconciled_all: bool,
    runs_succeeded_once: bool,
    reconcile_records: int,
) -> bool:
    """Lossy Redis needs reconciliation; AOF Redis must preserve jobs with no duplicate work."""
    if not runs_succeeded_once:
        return False
    if jobs_lost:
        return reconciled_all
    if jobs_preserved:
        return reconcile_records == 0
    return False


def now_epoch_ms() -> float:
    return datetime.now(UTC).timestamp() * 1000.0


def parse_iso_ms(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000.0


def reconcile_log_records(text: str) -> list[dict[str, Any]]:
    """Extract structured `reconciler_requeued_lost_run` records from worker JSON logs."""
    records: list[dict[str, Any]] = []
    for line in text.splitlines():
        if "reconciler_requeued_lost_run" not in line:
            continue
        start = line.find("{")
        if start < 0:
            continue
        try:
            parsed = json.loads(line[start:])
        except (json.JSONDecodeError, ValueError):
            continue
        if (
            isinstance(parsed, dict)
            and parsed.get("event") == "reconciler_requeued_lost_run"
            and parsed.get("run_id")
        ):
            records.append(
                {
                    "ts": parsed.get("ts"),
                    "component": parsed.get("component"),
                    "event": parsed.get("event"),
                    "run_id": parsed["run_id"],
                    "msg": parsed.get("msg"),
                }
            )
    return records


def poison_checks(
    events: list[dict[str, Any]],
    *,
    final_status: str,
    final_attempt: int,
    final_error_code: str | None,
    max_attempts: int,
) -> dict[str, Any]:
    started = [e.get("attempt") for e in events if e.get("type") == "run.started"]
    recovered = [e.get("attempt") for e in events if e.get("type") == "run.recovered"]
    terminal = [e for e in events if e.get("type") in TERMINAL_EVENT_TYPES]
    failed_events = [e for e in events if e.get("type") == "run.failed"]
    expected = list(range(1, max_attempts + 1))
    checks = {
        "final_failed_lease_expired": final_status == "failed"
        and final_error_code == "lease_expired",
        "attempt_equals_limit": final_attempt == max_attempts,
        "no_attempt_beyond_limit": started == expected,
        "recovery_bounded_to_attempts": recovered == expected,
        "single_terminal_failed_event": len(terminal) == 1
        and len(failed_events) == 1
        and failed_events[0].get("attempt") == max_attempts,
    }
    return {
        "ok": all(checks.values()),
        "checks": checks,
        "started_attempts": started,
        "recovered_attempts": recovered,
        "terminal_events": [
            {"type": e.get("type"), "attempt": e.get("attempt"), "code": e.get("code")}
            for e in terminal
        ],
    }


def scheduler_run_verdict(
    runs: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    schedule_id: str,
) -> dict[str, Any]:
    run = runs[0] if len(runs) == 1 else None
    started = [e for e in events if e.get("type") == "run.started"]
    succeeded = [e for e in events if e.get("type") == "run.succeeded"]
    checks = {
        "one_run_for_schedule": len(runs) == 1,
        "cron_trigger_fields": bool(
            run
            and run.get("trigger_type") == "cron"
            and run.get("schedule_id") == schedule_id
            and run.get("trigger_key")
        ),
        "succeeded_attempt_1": bool(
            run and run.get("status") == "succeeded" and run.get("attempt") == 1
        ),
        "single_started_and_succeeded_event": len(started) == 1
        and len(succeeded) == 1
        and bool(started)
        and bool(succeeded)
        and started[0].get("attempt") == 1
        and succeeded[0].get("attempt") == 1,
    }
    return {"ok": all(checks.values()), "checks": checks}


# -- docker/probe helpers ------------------------------------------------------------


def docker(*args: str, timeout: float = 90.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def compose_containers(project: str, service: str) -> list[str]:
    result = docker(
        "ps",
        "--filter",
        f"label=com.docker.compose.project={project}",
        "--filter",
        f"label=com.docker.compose.service={service}",
        "--format",
        "{{.Names}}",
    )
    if result.returncode != 0:
        raise RuntimeError(f"docker ps failed: {result.stderr}")
    return sorted(line.strip() for line in result.stdout.splitlines() if line.strip())


def single_container(project: str, service: str) -> str:
    names = compose_containers(project, service)
    if len(names) != 1:
        raise RuntimeError(f"expected one {service} container in {project}, found {names}")
    return names[0]


def container_logs(name: str, tail: int = 1200) -> str:
    result = docker("logs", "--tail", str(tail), name)
    return (result.stdout or "") + (result.stderr or "")


def container_status(name: str) -> str:
    result = docker("inspect", "--format", "{{.State.Status}}", name)
    return result.stdout.strip() if result.returncode == 0 else "missing"


def container_health(name: str) -> str:
    fmt = "{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}"
    result = docker("inspect", "--format", fmt, name)
    return result.stdout.strip() if result.returncode == 0 else "missing"


def wait_container_status(name: str, wanted: set[str], timeout: float) -> str:
    deadline = time.monotonic() + timeout
    status = container_status(name)
    while time.monotonic() < deadline and status not in wanted:
        time.sleep(0.1)
        status = container_status(name)
    return status


def redis_int(redis_container: str, command: str, *args: str) -> int | None:
    result = docker("exec", redis_container, "redis-cli", command, *args)
    if result.returncode != 0:
        return None
    text = (result.stdout or "").strip()
    try:
        return int(text)
    except ValueError:
        return None


def readiness_probe(client: httpx.Client) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        response = client.get("/health/ready", timeout=5.0)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        try:
            body = response.json()
        except ValueError:
            body = {"raw": response.text[:200]}
        return {
            "epoch_ms": now_epoch_ms(),
            "status_code": response.status_code,
            "body": body,
            "latency_ms": latency_ms,
            "error": None,
        }
    except Exception as exc:
        return {
            "epoch_ms": now_epoch_ms(),
            "status_code": None,
            "body": None,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "error": repr(exc),
        }


def live_probe(client: httpx.Client) -> dict[str, Any]:
    started = time.perf_counter()
    try:
        response = client.get("/health/live", timeout=5.0)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 3)
        try:
            body = response.json()
        except ValueError:
            body = {"raw": response.text[:200]}
        return {
            "epoch_ms": now_epoch_ms(),
            "status_code": response.status_code,
            "body": body,
            "latency_ms": latency_ms,
            "error": None,
        }
    except Exception as exc:
        return {
            "epoch_ms": now_epoch_ms(),
            "status_code": None,
            "body": None,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "error": repr(exc),
        }


def wait_ready_200(client: httpx.Client, timeout: float) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    probe = readiness_probe(client)
    while time.monotonic() < deadline and probe["status_code"] != 200:
        time.sleep(0.25)
        probe = readiness_probe(client)
    return probe


def get_run(client: httpx.Client, run_id: str) -> dict[str, Any]:
    response = client.get(f"/runs/{run_id}")
    response.raise_for_status()
    return response.json()


def list_events(client: httpx.Client, run_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/runs/{run_id}/events", params={"limit": 100})
    response.raise_for_status()
    return list(response.json()["items"])


def find_event(
    events: list[dict[str, Any]], event_type: str, *, attempt: int | None = None
) -> dict[str, Any] | None:
    for event in events:
        if event.get("type") == event_type and (
            attempt is None or event.get("attempt") == attempt
        ):
            return event
    return None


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
        run = get_run(client, run_id)
        events = list_events(client, run_id)
        last_run, last_events = run, events
        if predicate(run, events):
            return run, events
        time.sleep(interval)
    raise TimeoutError(
        f"timed out waiting for {description}: status={last_run.get('status')} "
        f"attempt={last_run.get('attempt')} events={[e.get('type') for e in last_events]}"
    )


def find_worker_for_run(containers: list[str], run_id: str, timeout: float = 10.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        matches = [name for name in containers if run_id in container_logs(name)]
        if matches:
            return matches[0]
        time.sleep(0.05)
    raise RuntimeError(f"could not identify worker container processing run {run_id}")


def create_run(
    client: httpx.Client,
    *,
    label: str,
    work_seconds: float,
    timeout_seconds: int = 60,
    max_attempts: int = 3,
) -> dict[str, Any]:
    key = f"chaos-{label}-{uuid.uuid4().hex[:12]}"
    response = client.post(
        "/runs",
        json={
            "agent_name": "echo",
            "agent_version": "0.1.0",
            "input": {
                "message": f"chaos-{label}-{uuid.uuid4().hex[:8]}",
                "work_seconds": work_seconds,
            },
            "timeout_seconds": timeout_seconds,
            "max_attempts": max_attempts,
        },
        headers={"Idempotency-Key": key},
    )
    if response.status_code != 201:
        raise RuntimeError(f"POST /runs failed: {response.status_code} {response.text[:200]}")
    return response.json()


def runs_for_schedule(
    client: httpx.Client, schedule_id: str, *, max_pages: int = 10
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    offset = 0
    for _ in range(max_pages):
        response = client.get("/runs", params={"limit": 100, "offset": offset})
        response.raise_for_status()
        items = list(response.json()["items"])
        matches.extend(item for item in items if item.get("schedule_id") == schedule_id)
        if len(items) < 100:
            break
        offset += 100
    return matches


# -- scenarios -----------------------------------------------------------------------


def scenario_redis_restart(args: argparse.Namespace, client: httpx.Client) -> dict[str, Any]:
    workers = compose_containers(args.project, "worker")
    if len(workers) < 2:
        raise RuntimeError(f"need >=2 worker containers, found {workers}")
    redis_container = single_container(args.project, "redis")
    result: dict[str, Any] = {
        "scenario": "redis_restart",
        "worker_containers": workers,
        "redis_container": redis_container,
        "queued_runs_requested": args.queued_runs,
    }
    redis_killed = False
    redis_restarted = False
    try:
        result["health_before"] = readiness_probe(client)
        stopped_states: dict[str, str] = {}
        for name in workers:
            stop_result = docker("stop", "--time", "5", name)
            if stop_result.returncode != 0:
                raise RuntimeError(f"docker stop {name} failed: {stop_result.stderr}")
            stopped_states[name] = container_status(name)
        result["stopped_states"] = stopped_states

        created_epoch_ms = now_epoch_ms()
        run_ids: list[str] = []
        for index in range(args.queued_runs):
            body = create_run(
                client,
                label=f"redis-{index}",
                work_seconds=0.2,
                timeout_seconds=60,
                max_attempts=3,
            )
            run_ids.append(body["id"])
        result["run_ids"] = run_ids
        result["created_epoch_ms"] = created_epoch_ms
        result["runs_before"] = {
            run_id: get_run(client, run_id)["status"] for run_id in run_ids
        }
        result["queue_len_before_kill"] = redis_int(
            redis_container, "llen", "rq:queue:runs"
        )
        result["scheduled_len_before_kill"] = redis_int(
            redis_container, "zcard", "rq:scheduled:runs"
        )

        kill_epoch_ms = now_epoch_ms()
        kill_result = docker("kill", redis_container)
        redis_killed = True
        result["redis_kill"] = {
            "epoch_ms": kill_epoch_ms,
            "returncode": kill_result.returncode,
            "stderr": kill_result.stderr[:300],
        }

        degraded: dict[str, Any] | None = None
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            probe = readiness_probe(client)
            if probe["status_code"] == 503:
                degraded = probe
                break
            time.sleep(0.1)
        result["degraded_probe"] = degraded
        result["live_during_outage"] = live_probe(client)

        start_epoch_ms = now_epoch_ms()
        start_result = docker("start", redis_container)
        redis_restarted = True
        result["redis_start"] = {
            "epoch_ms": start_epoch_ms,
            "returncode": start_result.returncode,
            "stderr": start_result.stderr[:300],
        }
        result["ready_after_redis"] = wait_ready_200(client, timeout=30.0)
        result["queue_len_after_restart"] = redis_int(
            redis_container, "llen", "rq:queue:runs"
        )
        result["scheduled_len_after_restart"] = redis_int(
            redis_container, "zcard", "rq:scheduled:runs"
        )

        workers_start_epoch_ms = now_epoch_ms()
        for name in workers:
            start_worker = docker("start", name)
            if start_worker.returncode != 0:
                raise RuntimeError(f"docker start {name} failed: {start_worker.stderr}")
            wait_container_status(name, {"running"}, 15.0)
        result["workers_started_epoch_ms"] = workers_start_epoch_ms
        result["worker_states_after_start"] = {
            name: container_status(name) for name in workers
        }

        deadline = time.monotonic() + args.reconcile_timeout_seconds
        finals: dict[str, dict[str, Any]] = {}
        events_by_run: dict[str, list[dict[str, Any]]] = {}
        while time.monotonic() < deadline:
            finals = {run_id: get_run(client, run_id) for run_id in run_ids}
            if all(run["status"] in TERMINAL_STATUSES for run in finals.values()):
                break
            time.sleep(0.5)
        events_by_run = {run_id: list_events(client, run_id) for run_id in run_ids}
        result["final_runs"] = {
            run_id: {
                "status": run.get("status"),
                "attempt": run.get("attempt"),
                "started_at": run.get("started_at"),
                "finished_at": run.get("finished_at"),
            }
            for run_id, run in finals.items()
        }
        result["events_by_run"] = events_by_run
        last_finished = max(
            (run.get("finished_at") or "" for run in finals.values()), default=""
        )
        result["all_terminal_epoch_ms"] = (
            parse_iso_ms(last_finished) if last_finished else None
        )
        result["time_from_workers_start_to_all_terminal_seconds"] = (
            round(
                (result["all_terminal_epoch_ms"] - workers_start_epoch_ms) / 1000.0,
                3,
            )
            if result["all_terminal_epoch_ms"] is not None
            else None
        )
        result["time_from_redis_start_to_all_terminal_seconds"] = (
            round((result["all_terminal_epoch_ms"] - start_epoch_ms) / 1000.0, 3)
            if result["all_terminal_epoch_ms"] is not None
            else None
        )

        worker_logs = "\n".join(container_logs(name, tail=4000) for name in workers)
        reconcile_records = reconcile_log_records(worker_logs)
        result["reconcile_logs"] = reconcile_records
        logged_run_ids = {record["run_id"] for record in reconcile_records}

        runs_succeeded_once = all(
            finals[run_id].get("status") == "succeeded"
            and finals[run_id].get("attempt") == 1
            and [e["type"] for e in events_by_run[run_id]].count("run.started") == 1
            and [e["type"] for e in events_by_run[run_id]].count("run.succeeded") == 1
            for run_id in run_ids
        )
        jobs_lost = (
            result["queue_len_after_restart"] == 0
            and result["scheduled_len_after_restart"] == 0
        )
        jobs_preserved = (
            result["queue_len_after_restart"] == len(run_ids)
            and result["scheduled_len_after_restart"] == 0
        )
        reconciled_all = set(run_ids) <= logged_run_ids
        result["queue_jobs_lost_on_restart"] = jobs_lost
        result["queue_jobs_preserved_on_restart"] = jobs_preserved
        checks = {
            "ready_before_restart": result["health_before"]["status_code"] == 200,
            "workers_stopped_before_restart": all(
                state in {"exited", "dead"}
                for state in result["stopped_states"].values()
            ),
            "runs_queued_before_restart": all(
                status == "queued" for status in result["runs_before"].values()
            ),
            "queue_had_jobs_before_restart": result["queue_len_before_kill"]
            == len(run_ids),
            "readiness_degraded_during_outage": bool(
                degraded
                and degraded.get("status_code") == 503
                and (degraded.get("body") or {})
                .get("checks", {})
                .get("queue")
                == "error"
                and (degraded.get("body") or {})
                .get("checks", {})
                .get("database")
                == "ok"
            ),
            "live_ok_during_outage": result["live_during_outage"]["status_code"] == 200,
            "readiness_recovered_after_restart": result[
                "ready_after_redis"
            ]["status_code"]
            == 200,
            "queue_jobs_lost_or_preserved": jobs_lost or jobs_preserved,
            "workers_running_after_start": all(
                state == "running"
                for state in result["worker_states_after_start"].values()
            ),
            "all_runs_succeeded_attempt_1_once": runs_succeeded_once,
            # Lossy Redis: reconciler logs each lost run. AOF Redis: jobs never lost, so
            # reconciliation is not required (and must not duplicate work).
            "queue_recovery_valid": redis_restart_recovery_valid(
                jobs_lost=jobs_lost,
                jobs_preserved=jobs_preserved,
                reconciled_all=reconciled_all,
                runs_succeeded_once=runs_succeeded_once,
                reconcile_records=len(reconcile_records),
            ),
        }
        result["checks"] = checks
        result["passed"] = all(checks.values())
        return result
    finally:
        if redis_killed and not redis_restarted:
            docker("start", redis_container)
        for name in workers:
            if container_status(name) != "running":
                docker("start", name)
            wait_container_status(name, {"running"}, 15.0)
        if redis_killed:
            wait_ready_200(client, timeout=30.0)
        result["cleanup"] = {
            "workers": {name: container_status(name) for name in workers},
            "redis_status": container_status(redis_container),
        }


def scenario_duplicate_scheduler(
    args: argparse.Namespace, client: httpx.Client
) -> dict[str, Any]:
    workers = compose_containers(args.project, "worker")
    if len(workers) < 2:
        raise RuntimeError(f"need >=2 worker containers, found {workers}")
    scheduler_flags = {
        name: ("scheduler enabled=True" in container_logs(name, tail=4000))
        for name in workers
    }
    result: dict[str, Any] = {
        "scenario": "duplicate_scheduler",
        "worker_containers": workers,
        "scheduler_enabled_flags": scheduler_flags,
    }
    schedule_id: str | None = None
    try:
        message = f"chaos-cron-{uuid.uuid4().hex[:10]}"
        create_epoch_ms = now_epoch_ms()
        response = client.post(
            "/schedules",
            json={
                "agent_name": "echo",
                "agent_version": "0.1.0",
                "input": {"message": message, "work_seconds": 0.2},
                "cron_expr": "* * * * *",
                "timezone": "UTC",
                "timeout_seconds": 60,
                "max_attempts": 3,
                "enabled": True,
            },
        )
        if response.status_code != 201:
            raise RuntimeError(
                f"POST /schedules failed: {response.status_code} {response.text[:300]}"
            )
        schedule = response.json()
        schedule_id = schedule["id"]
        next_run_ms = parse_iso_ms(schedule["next_run_at"])
        wait_seconds = max(5.0, (next_run_ms - create_epoch_ms) / 1000.0 + 25.0)
        result["schedule"] = schedule
        result["create_epoch_ms"] = create_epoch_ms
        result["scheduled_next_run_at_epoch_ms"] = next_run_ms
        result["wait_timeout_seconds"] = round(wait_seconds, 3)

        first_seen_epoch_ms: float | None = None
        runs: list[dict[str, Any]] = []
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            runs = runs_for_schedule(client, schedule_id)
            if runs:
                first_seen_epoch_ms = now_epoch_ms()
                break
            time.sleep(0.25)
        result["first_run_seen_epoch_ms"] = first_seen_epoch_ms
        result["fire_delay_ms_from_next_run_at"] = (
            round(first_seen_epoch_ms - next_run_ms, 3)
            if first_seen_epoch_ms is not None
            else None
        )
        events: list[dict[str, Any]] = []
        if runs:
            run_id = runs[0]["id"]
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                current = get_run(client, run_id)
                if current["status"] in TERMINAL_STATUSES:
                    break
                time.sleep(0.1)
            time.sleep(3.0)  # grace to catch an extra duplicate slot run
            runs_final = runs_for_schedule(client, schedule_id)
            events = list_events(client, run_id)
        else:
            runs_final = []
        result["runs_final"] = runs_final
        result["events"] = events
        verdict = scheduler_run_verdict(runs_final, events, schedule_id=schedule_id)
        checks = {
            "two_scheduler_workers_enabled": all(scheduler_flags.values()),
            "schedule_created": True,
            "one_run_for_slot": verdict["checks"]["one_run_for_schedule"],
            "cron_trigger_fields": verdict["checks"]["cron_trigger_fields"],
            "succeeded_attempt_1": verdict["checks"]["succeeded_attempt_1"],
            "single_started_and_succeeded_event": verdict["checks"][
                "single_started_and_succeeded_event"
            ],
            "no_extra_run_after_grace": len(runs_final) == 1,
        }
        result["checks"] = checks
        result["verdict"] = verdict
        result["passed"] = all(checks.values())
        return result
    finally:
        if schedule_id is not None:
            try:
                disabled = client.patch(
                    f"/schedules/{schedule_id}", json={"enabled": False}, timeout=5.0
                )
                result["cleanup"] = {
                    "schedule_disabled_status": disabled.status_code,
                    "schedule_id": schedule_id,
                }
            except Exception as exc:
                result["cleanup"] = {"schedule_disable_error": repr(exc)}


def scenario_db_outage(args: argparse.Namespace, client: httpx.Client) -> dict[str, Any]:
    postgres = single_container(args.project, "postgres")
    redis_container = single_container(args.project, "redis")
    api_container = single_container(args.project, "api")
    workers = compose_containers(args.project, "worker")
    result: dict[str, Any] = {
        "scenario": "db_outage",
        "postgres_container": postgres,
        "redis_container": redis_container,
        "api_container": api_container,
        "worker_containers": workers,
    }
    stopped = False
    started = False
    try:
        result["health_before"] = readiness_probe(client)
        result["postgres_state_before"] = container_status(postgres)
        stop_epoch_ms = now_epoch_ms()
        stop_result = docker("stop", "--time", "5", postgres)
        stopped = True
        result["stop"] = {
            "epoch_ms": stop_epoch_ms,
            "returncode": stop_result.returncode,
            "stderr": stop_result.stderr[:300],
            "state": container_status(postgres),
        }
        degraded: dict[str, Any] | None = None
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            probe = readiness_probe(client)
            if probe["status_code"] == 503:
                degraded = probe
                break
            time.sleep(0.1)
        result["degraded_probe"] = degraded
        result["degraded_detection_seconds"] = (
            round((degraded["epoch_ms"] - stop_epoch_ms) / 1000.0, 3)
            if degraded and degraded.get("epoch_ms") is not None
            else None
        )
        result["live_during_outage"] = live_probe(client)
        result["during_outage"] = {
            "api": container_status(api_container),
            "workers": {name: container_status(name) for name in workers},
        }

        start_epoch_ms = now_epoch_ms()
        start_result = docker("start", postgres)
        started = True
        result["start"] = {
            "epoch_ms": start_epoch_ms,
            "returncode": start_result.returncode,
            "stderr": start_result.stderr[:300],
        }
        result["ready_after_postgres"] = wait_ready_200(client, timeout=45.0)
        result["readiness_recovery_seconds"] = (
            round(
                (result["ready_after_postgres"]["epoch_ms"] - start_epoch_ms) / 1000.0,
                3,
            )
            if result["ready_after_postgres"].get("epoch_ms") is not None
            else None
        )
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline and container_health(postgres) != "healthy":
            time.sleep(0.25)
        result["postgres_health_after"] = container_health(postgres)

        run = create_run(
            client, label="db-outage", work_seconds=0.2, timeout_seconds=60, max_attempts=3
        )
        result["recovery_run_id"] = run["id"]
        final_run, events = wait_for_state(
            client,
            run["id"],
            lambda r, e: r["status"] in TERMINAL_STATUSES,
            timeout=30.0,
            description="run after DB recovery",
        )
        result["recovery_run"] = final_run
        result["recovery_run_events"] = events

        container_states = {
            "api": container_status(api_container),
            "postgres": container_status(postgres),
            "redis": container_status(redis_container),
            "workers": {name: container_status(name) for name in workers},
        }
        result["container_states_after"] = container_states
        checks = {
            "ready_before_outage": result["health_before"]["status_code"] == 200,
            "postgres_stopped": result["stop"]["returncode"] == 0
            and result["stop"]["state"] in {"exited", "dead"},
            "degraded_detected": bool(
                degraded
                and degraded.get("status_code") == 503
                and (degraded.get("body") or {}).get("checks", {}).get("database")
                == "error"
                and (degraded.get("body") or {}).get("checks", {}).get("queue") == "ok"
            ),
            "live_stayed_ok": result["live_during_outage"]["status_code"] == 200,
            "readiness_recovered_200": result["ready_after_postgres"]["status_code"]
            == 200,
            "postgres_healthy_after": result["postgres_health_after"] == "healthy",
            "run_after_recovery_succeeds": final_run.get("status") == "succeeded"
            and final_run.get("attempt") == 1
            and [e.get("type") for e in events].count("run.started") == 1
            and [e.get("type") for e in events].count("run.succeeded") == 1,
            "containers_running_after": all(
                state == "running" for state in container_states["workers"].values()
            )
            and container_states["api"] == "running"
            and container_states["postgres"] == "running"
            and container_states["redis"] == "running",
        }
        result["checks"] = checks
        result["passed"] = all(checks.values())
        return result
    finally:
        if stopped and not started:
            docker("start", postgres)
        if stopped:
            wait_ready_200(client, timeout=45.0)
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline and container_health(postgres) != "healthy":
                time.sleep(0.25)
        result["cleanup"] = {
            "postgres_state": container_status(postgres),
            "postgres_health": container_health(postgres),
        }


def scenario_poison(args: argparse.Namespace, client: httpx.Client) -> dict[str, Any]:
    workers = compose_containers(args.project, "worker")
    if len(workers) < 2:
        raise RuntimeError(f"need >=2 worker containers, found {workers}")
    max_attempts = 2
    result: dict[str, Any] = {
        "scenario": "poison",
        "worker_containers": workers,
        "max_attempts": max_attempts,
        "work_seconds": 30.0,
    }
    killed_workers: list[str] = []
    try:
        run = create_run(
            client,
            label="poison",
            work_seconds=30.0,
            timeout_seconds=120,
            max_attempts=max_attempts,
        )
        run_id = run["id"]
        result["run_id"] = run_id
        run1, events1 = wait_for_state(
            client,
            run_id,
            lambda r, e: r["status"] == "running"
            and r["attempt"] == 1
            and find_event(e, "run.started", attempt=1) is not None,
            timeout=20.0,
            description="poison attempt 1 running",
        )
        target1 = find_worker_for_run(workers, run_id)
        kill1_epoch_ms = now_epoch_ms()
        kill1 = docker("kill", target1)
        killed_workers.append(target1)
        result["attempt1"] = {
            "run_started_at": run1.get("started_at"),
            "target_worker_container": target1,
            "kill_epoch_ms": kill1_epoch_ms,
            "kill_returncode": kill1.returncode,
            "killed_status": container_status(target1),
        }
        survivor = next((name for name in workers if name != target1), None)
        if survivor is None:
            raise RuntimeError("no surviving worker container for attempt 2")
        result["survivor_worker_container"] = survivor

        run2, events2 = wait_for_state(
            client,
            run_id,
            lambda r, e: find_event(e, "run.started", attempt=2) is not None
            and r["attempt"] == 2,
            timeout=args.poison_timeout_seconds,
            description="poison attempt 2 started",
        )
        recovered1 = find_event(events2, "run.recovered", attempt=1)
        started2 = find_event(events2, "run.started", attempt=2)
        result["attempt2"] = {
            "run_status_when_seen": run2.get("status"),
            "recovered_attempt1_event": recovered1,
            "started_attempt2_event": started2,
            "started_at": run2.get("started_at"),
            "kill1_to_attempt2_seconds": (
                round((parse_iso_ms(started2["created_at"]) - kill1_epoch_ms) / 1000.0, 3)
                if started2 is not None
                else None
            ),
        }
        kill2_epoch_ms = now_epoch_ms()
        kill2 = docker("kill", survivor)
        killed_workers.append(survivor)
        result["attempt2"]["kill_epoch_ms"] = kill2_epoch_ms
        result["attempt2"]["kill_returncode"] = kill2.returncode
        result["attempt2"]["killed_status"] = container_status(survivor)

        restart1_epoch_ms = now_epoch_ms()
        restart1 = docker("start", target1)
        killed_workers.remove(target1)
        result["worker_restart_for_final_reap"] = {
            "epoch_ms": restart1_epoch_ms,
            "returncode": restart1.returncode,
            "status": wait_container_status(target1, {"running"}, 10.0),
        }
        final_run, final_events = wait_for_state(
            client,
            run_id,
            lambda r, e: r["status"] in TERMINAL_STATUSES,
            timeout=args.poison_timeout_seconds,
            description="poison run terminal failure",
        )
        result["final_run"] = {
            "status": final_run.get("status"),
            "attempt": final_run.get("attempt"),
            "error_code": final_run.get("error_code"),
            "finished_at": final_run.get("finished_at"),
        }
        result["events"] = final_events
        verdict = poison_checks(
            final_events,
            final_status=final_run.get("status"),
            final_attempt=final_run.get("attempt"),
            final_error_code=final_run.get("error_code"),
            max_attempts=max_attempts,
        )
        checks = {
            "attempt1_killed": kill1.returncode == 0
            and result["attempt1"]["killed_status"] in {"exited", "dead"},
            "attempt1_recovered_lease_expired": bool(
                recovered1
                and recovered1.get("code") == "lease_expired"
                and recovered1.get("to_status") == "queued"
            ),
            "attempt2_started": started2 is not None,
            "attempt2_killed": kill2.returncode == 0
            and result["attempt2"]["killed_status"] in {"exited", "dead"},
            "attempt_limit_enforced": verdict["checks"]["final_failed_lease_expired"]
            and verdict["checks"]["attempt_equals_limit"],
            "no_attempt_beyond_limit": verdict["checks"][
                "no_attempt_beyond_limit"
            ],
            "recovery_bounded_to_attempts": verdict["checks"][
                "recovery_bounded_to_attempts"
            ],
            "single_terminal_failed_event": verdict["checks"][
                "single_terminal_failed_event"
            ],
        }
        result["verdict"] = verdict
        result["checks"] = checks
        result["passed"] = all(checks.values())
        return result
    finally:
        for name in workers:
            if container_status(name) != "running":
                docker("start", name)
            wait_container_status(name, {"running"}, 15.0)
        result["cleanup"] = {
            "worker_states": {name: container_status(name) for name in workers}
        }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="M3-T16 resilience chaos harness")
    parser.add_argument("--project", default="agent-platform-m3")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--queued-runs", type=int, default=4)
    parser.add_argument("--reconcile-timeout-seconds", type=float, default=120.0)
    parser.add_argument("--poison-timeout-seconds", type=float, default=120.0)
    parser.add_argument(
        "--scenario",
        choices=["all", "redis_restart", "duplicate_scheduler", "db_outage", "poison"],
        default="all",
    )
    parser.add_argument("--environment-note", default="")
    parser.add_argument("--output", default="reports/local/chaos-resilience.json")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    scenarios: dict[str, Any] = {}
    with httpx.Client(
        base_url=args.base_url.rstrip("/"),
        timeout=httpx.Timeout(30.0, connect=5.0),
    ) as client:
        scheduled = {
            "redis_restart": scenario_redis_restart,
            "duplicate_scheduler": scenario_duplicate_scheduler,
            "db_outage": scenario_db_outage,
            "poison": scenario_poison,
        }
        names = list(scheduled) if args.scenario == "all" else [args.scenario]
        for name in names:
            started = time.monotonic()
            try:
                outcome = scheduled[name](args, client)
            except Exception as exc:
                outcome = {
                    "scenario": name,
                    "passed": False,
                    "error": repr(exc),
                    "traceback": traceback.format_exc()[-2000:],
                }
            outcome["duration_seconds"] = round(time.monotonic() - started, 3)
            scenarios[name] = outcome
    payload = {
        "tool": "scripts/chaos_resilience.py",
        "finished_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "project": args.project,
        "base_url": args.base_url,
        "environment_note": args.environment_note,
        "results": scenarios,
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summary = {
        name: {
            "passed": value.get("passed"),
            "duration_seconds": value.get("duration_seconds"),
            "checks": value.get("checks"),
            "error": value.get("error"),
        }
        for name, value in scenarios.items()
    }
    print(json.dumps(summary, indent=2))
    print(f"raw JSON written to {output}")
    if not all(value.get("passed") for value in scenarios.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
