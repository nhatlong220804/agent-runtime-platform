"""M5-T03 fixture-set API: create from items or RAG golden generator, paginated detail."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..fixtures.contracts import Fixture, FixtureSet
from ..fixtures.service import FixtureSetService


class FixtureItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    payload: dict[str, Any]

    @field_validator("name")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class FixtureSetCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    source: str | None = Field(default=None, min_length=1, max_length=100)
    items: list[FixtureItemIn] | None = Field(default=None, max_length=5000)
    generator: Literal["rag_golden_set"] | None = None
    subset: str | None = Field(default=None, min_length=1, max_length=32)

    @field_validator("name", "source")
    @classmethod
    def reject_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value


class FixtureSetOut(BaseModel):
    id: str
    name: str
    source: str
    item_count: int
    hash: str
    created_at: datetime


class FixtureOut(BaseModel):
    id: str
    set_id: str
    name: str
    payload: dict[str, Any]
    payload_hash: str


class FixtureSetDetailOut(FixtureSetOut):
    items: list[FixtureOut]
    limit: int
    offset: int
    count: int


class FixtureSetListOut(BaseModel):
    items: list[FixtureSetOut]
    count: int


def to_fixture_set_out(fixture_set: FixtureSet) -> FixtureSetOut:
    return FixtureSetOut(
        id=fixture_set.id,
        name=fixture_set.name,
        source=fixture_set.source,
        item_count=fixture_set.item_count,
        hash=fixture_set.hash,
        created_at=fixture_set.created_at,
    )


def to_fixture_out(fixture: Fixture) -> FixtureOut:
    return FixtureOut(
        id=fixture.id,
        set_id=fixture.set_id,
        name=fixture.name,
        payload=fixture.payload,
        payload_hash=fixture.payload_hash,
    )


def build_fixtures_router(*, service: FixtureSetService) -> APIRouter:
    router = APIRouter()

    @router.post("/fixture-sets", response_model=FixtureSetOut, status_code=201)
    def create_fixture_set(payload: FixtureSetCreateRequest) -> FixtureSetOut:
        items = (
            None
            if payload.items is None
            else [{"name": item.name, "payload": item.payload} for item in payload.items]
        )
        fixture_set = service.create_fixture_set(
            name=payload.name,
            source=payload.source,
            items=items,
            generator=payload.generator,
            subset=payload.subset,
        )
        return to_fixture_set_out(fixture_set)

    @router.get("/fixture-sets", response_model=FixtureSetListOut)
    def list_fixture_sets() -> FixtureSetListOut:
        sets = service.list_fixture_sets()
        return FixtureSetListOut(
            items=[to_fixture_set_out(fixture_set) for fixture_set in sets],
            count=len(sets),
        )

    @router.get("/fixture-sets/{set_id}", response_model=FixtureSetDetailOut)
    def get_fixture_set(
        set_id: str,
        limit: int | None = Query(default=None, ge=1),
        offset: int = Query(default=0, ge=0),
    ) -> FixtureSetDetailOut:
        fixture_set = service.get_fixture_set(set_id)
        items, total, effective_limit, effective_offset = service.list_fixtures(
            fixture_set.id, limit=limit, offset=offset
        )
        base = to_fixture_set_out(fixture_set)
        return FixtureSetDetailOut(
            **base.model_dump(),
            items=[to_fixture_out(fixture) for fixture in items],
            limit=effective_limit,
            offset=effective_offset,
            count=total,
        )

    return router
