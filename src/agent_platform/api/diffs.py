"""M5-T04 diff job API: create an async diff, list and inspect job status."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ..diff.contracts import DiffJob
from ..diff.service import DiffService


class DiffCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version_id: str = Field(min_length=1, max_length=64)
    candidate_version_id: str = Field(min_length=1, max_length=64)
    fixture_set_id: str = Field(min_length=1, max_length=64)
    settings: dict[str, Any] = Field(default_factory=dict)


class DiffCreateOut(BaseModel):
    diff_id: str
    status: str


class DiffJobOut(BaseModel):
    id: str
    base_version_id: str
    candidate_version_id: str
    fixture_set_id: str
    status: str
    settings: dict[str, Any]
    summary: dict[str, Any] | None = None
    provenance: dict[str, Any] | None = None
    error_code: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class DiffJobListOut(BaseModel):
    items: list[DiffJobOut]
    count: int


def to_diff_job_out(job: DiffJob) -> DiffJobOut:
    return DiffJobOut(
        id=job.id,
        base_version_id=job.base_version_id,
        candidate_version_id=job.candidate_version_id,
        fixture_set_id=job.fixture_set_id,
        status=job.status,
        settings=job.settings,
        summary=job.summary,
        provenance=job.provenance,
        error_code=job.error_code,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )


def build_diffs_router(*, service: DiffService) -> APIRouter:
    router = APIRouter()

    @router.post("/diffs", response_model=DiffCreateOut, status_code=202)
    def create_diff(payload: DiffCreateRequest) -> DiffCreateOut:
        job = service.create_diff(
            base_version_id=payload.base_version_id,
            candidate_version_id=payload.candidate_version_id,
            fixture_set_id=payload.fixture_set_id,
            settings=payload.settings,
        )
        return DiffCreateOut(diff_id=job.id, status=job.status)

    @router.get("/diffs", response_model=DiffJobListOut)
    def list_diffs(status: str | None = Query(default=None)) -> DiffJobListOut:
        jobs = service.list_diffs(status=status)
        return DiffJobListOut(
            items=[to_diff_job_out(job) for job in jobs], count=len(jobs)
        )

    @router.get("/diffs/{diff_id}", response_model=DiffJobOut)
    def get_diff(diff_id: str) -> DiffJobOut:
        return to_diff_job_out(service.get_diff(diff_id))

    return router
