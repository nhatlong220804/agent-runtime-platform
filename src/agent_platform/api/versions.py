"""M5-T02 agent version registry API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..versions.contracts import AgentVersion
from ..versions.service import PROMPT_REF_PATTERN, VersionService


class AgentToolRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    version: str = Field(min_length=1, max_length=64)

    @field_validator("name", "version")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class AgentVersionCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=100)
    prompt_ref: str = Field(min_length=1, max_length=512, pattern=PROMPT_REF_PATTERN.pattern)
    tools: list[AgentToolRef] = Field(default_factory=list, max_length=64)
    settings: dict[str, Any] = Field(default_factory=dict)

    @field_validator("version", "model")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value


class AgentVersionOut(BaseModel):
    id: str
    agent_id: str
    agent_name: str
    version: str
    model: str
    prompt_ref: str
    tools: list[dict[str, str]]
    settings: dict[str, Any]
    config_hash: str
    created_at: datetime


class AgentVersionListOut(BaseModel):
    items: list[AgentVersionOut]
    count: int


def to_agent_version_out(version: AgentVersion) -> AgentVersionOut:
    return AgentVersionOut(
        id=version.id,
        agent_id=version.agent_id,
        agent_name=version.agent_name,
        version=version.version,
        model=version.model,
        prompt_ref=version.prompt_ref,
        tools=[dict(tool) for tool in version.tools],
        settings=version.settings,
        config_hash=version.config_hash,
        created_at=version.created_at,
    )


def build_versions_router(*, service: VersionService) -> APIRouter:
    router = APIRouter()

    @router.post(
        "/agents/{name}/versions", response_model=AgentVersionOut, status_code=201
    )
    def create_version(name: str, payload: AgentVersionCreateRequest) -> AgentVersionOut:
        version = service.create_version(
            agent_name=name,
            version=payload.version,
            model=payload.model,
            prompt_ref=payload.prompt_ref,
            tools=[tool.model_dump() for tool in payload.tools],
            settings=payload.settings,
        )
        return to_agent_version_out(version)

    @router.get("/agents/{name}/versions", response_model=AgentVersionListOut)
    def list_versions(name: str) -> AgentVersionListOut:
        versions = service.list_versions(name)
        return AgentVersionListOut(
            items=[to_agent_version_out(version) for version in versions],
            count=len(versions),
        )

    @router.get("/agent-versions/{version_id}", response_model=AgentVersionOut)
    def get_version(version_id: str) -> AgentVersionOut:
        return to_agent_version_out(service.get_version(version_id))

    return router
