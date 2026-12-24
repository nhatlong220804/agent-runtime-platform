"""M5 diff API: create async diffs, read provenance/exclusions, paginated items."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ..diff.contracts import DiffItem, DiffJob
from ..diff.service import (
    DiffService,
    derive_exclusions,
    derive_fixed_failures,
    derive_regressions,
)

MONEY_QUANTUM = Decimal("0.000001")


def _money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(Decimal(value).quantize(MONEY_QUANTUM))


class DiffCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_version_id: str = Field(min_length=1, max_length=64)
    candidate_version_id: str = Field(min_length=1, max_length=64)
    fixture_set_id: str = Field(min_length=1, max_length=64)
    settings: dict[str, Any] = Field(default_factory=dict)


class DiffCreateOut(BaseModel):
    diff_id: str
    status: str


class DiffExclusionOut(BaseModel):
    fixture_id: str
    side: str
    reason: str


class DiffFlaggedItemOut(BaseModel):
    fixture_id: str
    flags: list[str]
    explanation_codes: list[str]


class DiffItemOut(BaseModel):
    id: str
    diff_id: str
    fixture_id: str
    fixture_name: str | None = None
    base_run_id: str | None = None
    candidate_run_id: str | None = None
    outcome_base: str | None = None
    outcome_candidate: str | None = None
    latency_base_ms: int | None = None
    latency_candidate_ms: int | None = None
    cost_base: str | None = None
    cost_candidate: str | None = None
    tokens_base: dict[str, Any] | None = None
    tokens_candidate: dict[str, Any] | None = None
    flags: list[str] = Field(default_factory=list)
    explanation_codes: list[str] = Field(default_factory=list)
    excluded_side: str | None = None
    exclusion_reason: str | None = None


class DiffItemListOut(BaseModel):
    items: list[DiffItemOut]
    limit: int
    offset: int
    count: int


class DiffJobOut(BaseModel):
    id: str
    base_version_id: str
    candidate_version_id: str
    fixture_set_id: str
    status: str
    settings: dict[str, Any]
    summary: dict[str, Any] | None = None
    provenance: dict[str, Any] | None = None
    exclusions: list[DiffExclusionOut] = Field(default_factory=list)
    regressions: list[DiffFlaggedItemOut] = Field(default_factory=list)
    fixed_failures: list[DiffFlaggedItemOut] = Field(default_factory=list)
    error_code: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class DiffJobListOut(BaseModel):
    items: list[DiffJobOut]
    count: int


def to_diff_item_out(
    item: DiffItem, *, fixture_name: str | None = None
) -> DiffItemOut:
    return DiffItemOut(
        id=item.id,
        diff_id=item.diff_id,
        fixture_id=item.fixture_id,
        fixture_name=fixture_name,
        base_run_id=item.base_run_id,
        candidate_run_id=item.candidate_run_id,
        outcome_base=item.outcome_base,
        outcome_candidate=item.outcome_candidate,
        latency_base_ms=item.latency_base_ms,
        latency_candidate_ms=item.latency_candidate_ms,
        cost_base=_money(item.cost_base),
        cost_candidate=_money(item.cost_candidate),
        tokens_base=item.tokens_base,
        tokens_candidate=item.tokens_candidate,
        flags=list(item.flags),
        explanation_codes=list(item.explanation_codes),
        excluded_side=item.excluded_side,
        exclusion_reason=item.exclusion_reason,
    )


def to_diff_job_out(
    job: DiffJob, items: list[DiffItem] | None = None
) -> DiffJobOut:
    related = items or []
    return DiffJobOut(
        id=job.id,
        base_version_id=job.base_version_id,
        candidate_version_id=job.candidate_version_id,
        fixture_set_id=job.fixture_set_id,
        status=job.status,
        settings=job.settings,
        summary=job.summary,
        provenance=job.provenance,
        exclusions=[
            DiffExclusionOut(
                fixture_id=row.fixture_id, side=row.side, reason=row.reason
            )
            for row in derive_exclusions(related)
        ],
        regressions=[
            DiffFlaggedItemOut(
                fixture_id=row.fixture_id,
                flags=row.flags,
                explanation_codes=row.explanation_codes,
            )
            for row in derive_regressions(related)
        ],
        fixed_failures=[
            DiffFlaggedItemOut(
                fixture_id=row.fixture_id,
                flags=row.flags,
                explanation_codes=row.explanation_codes,
            )
            for row in derive_fixed_failures(related)
        ],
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
            items=[
                to_diff_job_out(job, service.list_items(job.id)) for job in jobs
            ],
            count=len(jobs),
        )

    @router.get("/diffs/{diff_id}", response_model=DiffJobOut)
    def get_diff(diff_id: str) -> DiffJobOut:
        job = service.get_diff(diff_id)
        return to_diff_job_out(job, service.list_items(job.id))

    @router.get("/diffs/{diff_id}/items", response_model=DiffItemListOut)
    def list_diff_items(
        diff_id: str,
        limit: int | None = Query(default=None, ge=1),
        offset: int = Query(default=0, ge=0),
        flag: str | None = Query(default=None),
    ) -> DiffItemListOut:
        job = service.get_diff(diff_id)
        items, total, effective_limit, effective_offset = service.page_items(
            job.id, limit=limit, offset=offset, flag=flag
        )
        names = service.fixture_names(job)
        return DiffItemListOut(
            items=[
                to_diff_item_out(item, fixture_name=names.get(item.fixture_id))
                for item in items
            ],
            limit=effective_limit,
            offset=effective_offset,
            count=total,
        )

    @router.get(
        "/diffs/{diff_id}/items/{fixture_ref}", response_model=DiffItemOut
    )
    def get_diff_item(diff_id: str, fixture_ref: str) -> DiffItemOut:
        job = service.get_diff(diff_id)
        item = service.get_item(job.id, fixture_ref)
        names = service.fixture_names(job)
        return to_diff_item_out(
            item, fixture_name=names.get(item.fixture_id)
        )

    return router
