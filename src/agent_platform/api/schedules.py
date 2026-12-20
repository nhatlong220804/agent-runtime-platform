"""Cron schedule CRUD API (M3-T05)."""

from __future__ import annotations

from fastapi import APIRouter, Query

from ..service.schedules import ScheduleService
from .schemas import (
    ScheduleCreateRequest,
    ScheduleListOut,
    ScheduleOut,
    SchedulePatchRequest,
    to_schedule_out,
)


def build_schedule_router(*, service: ScheduleService) -> APIRouter:
    router = APIRouter()

    @router.post("/schedules", response_model=ScheduleOut, status_code=201)
    def create_schedule(payload: ScheduleCreateRequest) -> ScheduleOut:
        schedule = service.create_schedule(
            agent_name=payload.agent_name,
            agent_version=payload.agent_version,
            cron_expr=payload.cron_expr,
            timezone=payload.timezone,
            input=payload.input.model_dump(),
            timeout_seconds=payload.timeout_seconds,
            max_attempts=payload.max_attempts,
            enabled=payload.enabled,
        )
        return to_schedule_out(schedule)

    @router.get("/schedules", response_model=ScheduleListOut)
    def list_schedules(enabled: bool | None = Query(default=None)) -> ScheduleListOut:
        items = service.list_schedules(enabled=enabled)
        return ScheduleListOut(
            items=[to_schedule_out(schedule) for schedule in items], count=len(items)
        )

    @router.patch("/schedules/{schedule_id}", response_model=ScheduleOut)
    def patch_schedule(schedule_id: str, payload: SchedulePatchRequest) -> ScheduleOut:
        changes = payload.model_dump(exclude_unset=True)
        updated = service.patch_schedule(schedule_id, changes=changes)
        return to_schedule_out(updated)

    return router
