"""In-memory repository with the same contract as the SQL repository.

Used by unit/API tests (deterministic, no services). It uses one lock so guarded updates and
concurrent claim tests behave like single-row transactions. It is NOT a substitute for the
PostgreSQL integration suite for proving database concurrency.
"""

from __future__ import annotations

import copy
import threading
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any

from ..domain.errors import IdempotencyKeyExists, TriggerKeyExists
from ..domain.models import Run, RunEvent, Schedule
from ..domain.status import RunStatus


def _clone_run(run: Run) -> Run:
    return copy.deepcopy(run)


class InMemoryRepository:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._runs: dict[str, Run] = {}
        self._events: dict[str, list[RunEvent]] = {}
        self._schedules: dict[str, Schedule] = {}
        self.healthy = True

    def ping(self) -> bool:
        return self.healthy

    def get_run(self, run_id: str) -> Run | None:
        with self._lock:
            run = self._runs.get(run_id)
            return _clone_run(run) if run is not None else None

    def find_by_idempotency(self, agent_name: str, idempotency_key: str) -> Run | None:
        with self._lock:
            for run in self._runs.values():
                if run.agent_name == agent_name and run.idempotency_key == idempotency_key:
                    return _clone_run(run)
        return None

    def find_by_trigger_key(self, trigger_key: str) -> Run | None:
        with self._lock:
            for run in self._runs.values():
                if run.trigger_key == trigger_key:
                    return _clone_run(run)
        return None

    def list_runs(
        self,
        *,
        status: str | None = None,
        agent_name: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Run], int]:
        with self._lock:
            runs = list(self._runs.values())
            if status is not None:
                runs = [r for r in runs if str(r.status) == str(status)]
            if agent_name is not None:
                runs = [r for r in runs if r.agent_name == agent_name]
            runs.sort(key=lambda r: (r.created_at, r.id), reverse=True)
            total = len(runs)
            page = runs[offset : offset + limit]
            return [_clone_run(r) for r in page], total

    def list_events(
        self,
        run_id: str,
        limit: int = 20,
        offset: int = 0,
        after_seq: int | None = None,
    ) -> tuple[list[RunEvent], int]:
        with self._lock:
            events = sorted(self._events.get(run_id, []), key=lambda e: e.seq or 0)
            if after_seq is not None:
                events = [e for e in events if (e.seq or 0) > after_seq]
            total = len(events)
            page = events[offset : offset + limit]
            return [copy.deepcopy(e) for e in page], total

    def get_schedule(self, schedule_id: str) -> Schedule | None:
        with self._lock:
            schedule = self._schedules.get(schedule_id)
            return copy.deepcopy(schedule) if schedule is not None else None

    def create_schedule(self, schedule: Schedule) -> Schedule:
        with self._lock:
            if schedule.id in self._schedules:
                raise ValueError("schedule id already exists")
            self._schedules[schedule.id] = copy.deepcopy(schedule)
            return copy.deepcopy(schedule)

    def list_schedules(self, *, enabled: bool | None = None) -> list[Schedule]:
        with self._lock:
            items = list(self._schedules.values())
            if enabled is not None:
                items = [s for s in items if s.enabled == enabled]
            items.sort(key=lambda s: (s.next_run_at, s.id))
            return [copy.deepcopy(s) for s in items]

    def update_schedule(self, schedule: Schedule) -> Schedule | None:
        with self._lock:
            if schedule.id not in self._schedules:
                return None
            self._schedules[schedule.id] = copy.deepcopy(schedule)
            return copy.deepcopy(schedule)

    def oldest_queued_at(self) -> datetime | None:
        with self._lock:
            queued = [
                r.created_at for r in self._runs.values() if r.status == RunStatus.QUEUED
            ]
        return min(queued) if queued else None

    def latest_running_heartbeat_at(self) -> datetime | None:
        with self._lock:
            heartbeats = [
                r.heartbeat_at
                for r in self._runs.values()
                if r.status == RunStatus.RUNNING and r.heartbeat_at is not None
            ]
        return max(heartbeats) if heartbeats else None

    def count_running(self) -> int:
        with self._lock:
            return sum(1 for r in self._runs.values() if r.status == RunStatus.RUNNING)

    def list_stale_running(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._lock:
            stale = [
                r
                for r in self._runs.values()
                if r.status == RunStatus.RUNNING
                and r.heartbeat_at is not None
                and r.heartbeat_at < cutoff
            ]
            stale.sort(key=lambda r: r.heartbeat_at or cutoff)
            return [_clone_run(r) for r in stale[:limit]]

    def list_queued_before(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._lock:
            queued = [
                r
                for r in self._runs.values()
                if r.status == RunStatus.QUEUED and r.available_at <= cutoff
            ]
            queued.sort(key=lambda r: (r.available_at, r.created_at, r.id))
            return [_clone_run(r) for r in queued[:limit]]

    def list_expired_leases(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._lock:
            expired = [
                r
                for r in self._runs.values()
                if r.status == RunStatus.RUNNING
                and r.lease_expires_at is not None
                and r.lease_expires_at < cutoff
            ]
            expired.sort(key=lambda r: (r.lease_expires_at, r.id))
            return [_clone_run(r) for r in expired[:limit]]

    def create_run(self, run: Run, events: Sequence[RunEvent]) -> Run:
        with self._lock:
            for existing in self._runs.values():
                if (
                    existing.agent_name == run.agent_name
                    and existing.idempotency_key == run.idempotency_key
                ):
                    raise IdempotencyKeyExists("duplicate (agent_name, idempotency_key)")
                if run.trigger_key is not None and existing.trigger_key == run.trigger_key:
                    raise TriggerKeyExists("duplicate trigger_key")
            stored = _clone_run(run)
            self._runs[stored.id] = stored
            self._events[stored.id] = [
                replace(copy.deepcopy(ev), seq=seq) for seq, ev in enumerate(events, start=1)
            ]
            return _clone_run(stored)

    def guarded_update(
        self,
        run_id: str,
        *,
        expected_row_version: int,
        expected_status: RunStatus | str,
        changes: dict[str, Any],
        events: Sequence[RunEvent],
        now: datetime,
        bump_version: bool = True,
        extra_conditions: dict[str, Any] | None = None,
    ) -> Run | None:
        with self._lock:
            current = self._runs.get(run_id)
            if current is None:
                return None
            if str(current.status) != str(expected_status):
                return None
            if current.row_version != expected_row_version:
                return None
            for key, value in (extra_conditions or {}).items():
                if getattr(current, key) != value:
                    return None

            patch: dict[str, Any] = {}
            for key, value in changes.items():
                if key == "status":
                    value = value if isinstance(value, RunStatus) else RunStatus(value)
                patch[key] = value
            patch["updated_at"] = now
            if bump_version:
                patch["row_version"] = current.row_version + 1
            updated = replace(current, **patch)
            self._runs[run_id] = updated

            existing_events = self._events.setdefault(run_id, [])
            next_seq = max((e.seq or 0 for e in existing_events), default=0)
            for offset, event in enumerate(events, start=1):
                existing_events.append(replace(copy.deepcopy(event), seq=next_seq + offset))
            return _clone_run(updated)

    def heartbeat(
        self,
        run_id: str,
        attempt_token: str,
        *,
        now: datetime,
        lease_expires_at: datetime,
    ) -> bool:
        with self._lock:
            current = self._runs.get(run_id)
            if (
                current is None
                or current.status != RunStatus.RUNNING
                or current.attempt_token != attempt_token
            ):
                return False
            self._runs[run_id] = replace(
                current, heartbeat_at=now, lease_expires_at=lease_expires_at
            )
            return True
