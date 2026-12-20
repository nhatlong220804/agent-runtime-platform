"""Cron schedule CRUD service (M3-T05)."""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from datetime import datetime
from typing import Any

from ..config import Settings
from ..domain.errors import InvalidRequest, ScheduleNotFound
from ..domain.models import Schedule, validate_run_spec
from ..scheduler.cron import CronExpressionError, next_cron_occurrence

logger = logging.getLogger("agent_platform.scheduler")


class ScheduleService:
    def __init__(self, repository: Any, clock: Any, settings: Settings | None = None) -> None:
        self.repo = repository
        self.clock = clock
        self.settings = settings or Settings()

    def create_schedule(
        self,
        *,
        agent_name: str,
        agent_version: str,
        cron_expr: str,
        timezone: str,
        input: dict[str, Any],
        timeout_seconds: int | None = None,
        max_attempts: int | None = None,
        enabled: bool = True,
    ) -> Schedule:
        timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else self.settings.run_default_timeout_seconds
        )
        attempts = (
            max_attempts if max_attempts is not None else self.settings.run_default_max_attempts
        )
        validate_run_spec(
            agent_name=agent_name,
            agent_version=agent_version,
            input=input,
            timeout_seconds=timeout,
            max_attempts=attempts,
            max_input_bytes=self.settings.run_input_max_bytes,
        )
        self._validate_text("cron_expr", cron_expr)
        self._validate_text("timezone", timezone)
        if not isinstance(enabled, bool):
            raise InvalidRequest("enabled must be a boolean")
        now = self.clock.now()
        schedule_id = str(uuid.uuid4())
        next_run = self._next_run(cron_expr, timezone, after=now, schedule_id=schedule_id)
        schedule = Schedule(
            id=schedule_id,
            agent_name=agent_name,
            agent_version=agent_version,
            cron_expr=cron_expr,
            timezone=timezone,
            input=input,
            timeout_seconds=timeout,
            max_attempts=attempts,
            enabled=enabled,
            next_run_at=next_run,
            last_slot_utc=None,
            created_at=now,
            updated_at=now,
        )
        return self.repo.create_schedule(schedule)

    def list_schedules(self, *, enabled: bool | None = None) -> list[Schedule]:
        return self.repo.list_schedules(enabled=enabled)

    def get_schedule(self, schedule_id: str) -> Schedule:
        schedule = self.repo.get_schedule(schedule_id)
        if schedule is None:
            raise ScheduleNotFound(f"schedule {schedule_id} not found")
        return schedule

    def patch_schedule(self, schedule_id: str, *, changes: dict[str, Any]) -> Schedule:
        existing = self.get_schedule(schedule_id)
        allowed = {"enabled", "cron_expr", "timezone"}
        unknown = set(changes) - allowed
        if unknown:
            raise InvalidRequest(
                f"unknown schedule fields: {', '.join(sorted(str(k) for k in unknown))}"
            )
        if not changes:
            raise InvalidRequest("no schedule fields provided")

        new_enabled = existing.enabled
        new_cron = existing.cron_expr
        new_timezone = existing.timezone
        if "enabled" in changes:
            value = changes["enabled"]
            if not isinstance(value, bool):
                raise InvalidRequest("enabled must be a boolean")
            new_enabled = value
        if "cron_expr" in changes:
            value = changes["cron_expr"]
            self._validate_text("cron_expr", value)
            new_cron = value
        if "timezone" in changes:
            value = changes["timezone"]
            self._validate_text("timezone", value)
            new_timezone = value

        if (
            new_enabled == existing.enabled
            and new_cron == existing.cron_expr
            and new_timezone == existing.timezone
        ):
            return existing

        now = self.clock.now()
        next_run = existing.next_run_at
        if (
            new_cron != existing.cron_expr
            or new_timezone != existing.timezone
            or (new_enabled and not existing.enabled)
        ):
            next_run = self._next_run(new_cron, new_timezone, after=now, schedule_id=existing.id)
        updated = replace(
            existing,
            enabled=new_enabled,
            cron_expr=new_cron,
            timezone=new_timezone,
            next_run_at=next_run,
            updated_at=now,
        )
        stored = self.repo.update_schedule(updated)
        if stored is None:
            raise ScheduleNotFound(f"schedule {schedule_id} not found")
        return stored

    @staticmethod
    def _validate_text(name: str, value: Any) -> None:
        if not isinstance(value, str) or not (1 <= len(value) <= 64):
            raise InvalidRequest(f"{name} must be a string of 1..64 characters")

    def _next_run(
        self, cron_expr: str, timezone: str, *, after: datetime, schedule_id: str
    ) -> datetime:
        skipped: list[datetime] = []
        try:
            result = next_cron_occurrence(
                cron_expr, timezone, after=after, on_skipped=skipped.append
            )
        except CronExpressionError as exc:
            raise InvalidRequest(str(exc)) from exc
        for wall in skipped:
            logger.warning(
                "scheduler_skipped_nonexistent_local_slot "
                "schedule_id=%s timezone=%s slot_local=%s",
                schedule_id,
                timezone,
                wall.isoformat(),
                extra={
                    "event": "scheduler_skipped_nonexistent_local_slot",
                    "schedule_id": schedule_id,
                    "timezone": timezone,
                    "slot_local": wall.isoformat(),
                },
            )
        return result
