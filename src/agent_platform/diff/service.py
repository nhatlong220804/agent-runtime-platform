"""Diff job lifecycle service (M5-T04)."""

from __future__ import annotations

import uuid
from typing import Any

from ..config import Settings
from ..domain.clock import Clock, SystemClock
from ..domain.errors import InvalidRequest
from ..fixtures.errors import FixtureSetNotFound
from ..versions.errors import AgentVersionNotFound
from .contracts import (
    DEFAULT_CONCURRENCY,
    DEFAULT_WAIT_TIMEOUT_SECONDS,
    DIFF_STATUSES,
    MAX_ATTEMPTS,
    MAX_CONCURRENCY,
    MAX_TIMEOUT_SECONDS,
    MAX_WAIT_TIMEOUT_SECONDS,
    DiffItem,
    DiffJob,
)
from .errors import DiffNotFound

_DIFF_SETTINGS_KEYS = frozenset(
    {"concurrency", "timeout_seconds", "max_attempts", "wait_timeout_seconds"}
)


def _int_setting(
    raw: dict[str, Any], key: str, default: int, lo: int, hi: int
) -> int:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidRequest(f"settings.{key} must be an integer")
    if not (lo <= value <= hi):
        raise InvalidRequest(f"settings.{key} must be between {lo} and {hi}")
    return value


def normalize_diff_settings(
    raw: Any,
    *,
    default_timeout_seconds: int,
    default_max_attempts: int,
    default_wait_timeout_seconds: int = DEFAULT_WAIT_TIMEOUT_SECONDS,
) -> dict[str, int]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise InvalidRequest("settings must be a JSON object")
    unknown = sorted(set(raw) - _DIFF_SETTINGS_KEYS)
    if unknown:
        raise InvalidRequest(f"unknown diff settings: {', '.join(unknown)}")
    return {
        "concurrency": _int_setting(
            raw, "concurrency", DEFAULT_CONCURRENCY, 1, MAX_CONCURRENCY
        ),
        "timeout_seconds": _int_setting(
            raw, "timeout_seconds", default_timeout_seconds, 1, MAX_TIMEOUT_SECONDS
        ),
        "max_attempts": _int_setting(
            raw, "max_attempts", default_max_attempts, 1, MAX_ATTEMPTS
        ),
        "wait_timeout_seconds": _int_setting(
            raw,
            "wait_timeout_seconds",
            default_wait_timeout_seconds,
            1,
            MAX_WAIT_TIMEOUT_SECONDS,
        ),
    }


def _require_uuid(value: Any, error_type: type[Exception], message: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise error_type(message) from exc


class DiffService:
    def __init__(
        self,
        repository: Any,
        clock: Clock | None = None,
        settings: Settings | None = None,
        queue: Any = None,
    ) -> None:
        self.repo = repository
        self.clock = clock or SystemClock()
        self.settings = settings or Settings()
        self.queue = queue

    def create_diff(
        self,
        *,
        base_version_id: Any,
        candidate_version_id: Any,
        fixture_set_id: Any,
        settings: Any = None,
    ) -> DiffJob:
        base_id = _require_uuid(
            base_version_id,
            AgentVersionNotFound,
            f"agent version {base_version_id} not found",
        )
        candidate_id = _require_uuid(
            candidate_version_id,
            AgentVersionNotFound,
            f"agent version {candidate_version_id} not found",
        )
        if self.repo.get_agent_version(base_id) is None:
            raise AgentVersionNotFound(f"agent version {base_id} not found")
        if self.repo.get_agent_version(candidate_id) is None:
            raise AgentVersionNotFound(f"agent version {candidate_id} not found")
        set_id = _require_uuid(
            fixture_set_id,
            FixtureSetNotFound,
            f"fixture set {fixture_set_id} not found",
        )
        if self.repo.get_fixture_set(set_id) is None:
            raise FixtureSetNotFound(f"fixture set {set_id} not found")
        normalized = normalize_diff_settings(
            settings,
            default_timeout_seconds=self.settings.run_default_timeout_seconds,
            default_max_attempts=self.settings.run_default_max_attempts,
            default_wait_timeout_seconds=self.settings.diff_default_wait_timeout_seconds,
        )
        job = DiffJob(
            id=str(uuid.uuid4()),
            base_version_id=base_id,
            candidate_version_id=candidate_id,
            fixture_set_id=set_id,
            status="queued",
            settings=normalized,
            summary=None,
            provenance=None,
            error_code=None,
            created_at=self.clock.now(),
        )
        stored = self.repo.create_diff_job(job)
        if self.queue is not None:
            self.queue.enqueue_diff(stored.id)
        return stored

    def get_diff(self, diff_id: Any) -> DiffJob:
        normalized = _require_uuid(
            diff_id, DiffNotFound, f"diff {diff_id} not found"
        )
        job = self.repo.get_diff_job(normalized)
        if job is None:
            raise DiffNotFound(f"diff {normalized} not found")
        return job

    def list_diffs(self, *, status: str | None = None) -> list[DiffJob]:
        if status is not None and status not in DIFF_STATUSES:
            raise InvalidRequest(
                f"unknown diff status: {status}; expected one of {', '.join(DIFF_STATUSES)}"
            )
        return self.repo.list_diff_jobs(status=status)

    def mark_running(self, diff_id: str) -> DiffJob | None:
        return self.repo.transition_diff_job(
            diff_id,
            expected_status="queued",
            to_status="running",
            changes={"started_at": self.clock.now()},
        )

    def mark_succeeded(
        self,
        diff_id: str,
        *,
        summary: dict[str, Any],
        provenance: dict[str, Any],
    ) -> DiffJob | None:
        return self.repo.transition_diff_job(
            diff_id,
            expected_status="running",
            to_status="succeeded",
            changes={
                "summary": summary,
                "provenance": provenance,
                "error_code": None,
                "finished_at": self.clock.now(),
            },
        )

    def mark_failed(
        self,
        diff_id: str,
        *,
        error_code: str,
        summary: dict[str, Any] | None = None,
        provenance: dict[str, Any] | None = None,
    ) -> DiffJob | None:
        return self.repo.transition_diff_job(
            diff_id,
            expected_status="running",
            to_status="failed",
            changes={
                "summary": summary,
                "provenance": provenance,
                "error_code": error_code[:64],
                "finished_at": self.clock.now(),
            },
        )

    def list_items(self, diff_id: Any) -> list[DiffItem]:
        job = self.get_diff(diff_id)
        return self.repo.list_diff_items(job.id)


__all__ = ["DiffService", "normalize_diff_settings"]
