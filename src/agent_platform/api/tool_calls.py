"""M4-T05 tool-call gateway API."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from ..mcp.gateway import ToolGateway


class ToolRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    version: str | None = Field(default=None, min_length=1, max_length=64)


class ToolCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(min_length=1, max_length=64)
    attempt_token: uuid.UUID
    tool: ToolRef
    arguments: dict[str, Any]
    step: int = Field(ge=0)


def build_tool_calls_router(*, gateway: ToolGateway) -> APIRouter:
    router = APIRouter()

    @router.post("/tool-calls")
    def call_tool(payload: ToolCallRequest) -> JSONResponse:
        result = gateway.handle_tool_call(
            run_id=payload.run_id,
            attempt_token=str(payload.attempt_token),
            tool_name=payload.tool.name,
            tool_version=payload.tool.version,
            arguments=payload.arguments,
            step=payload.step,
        )
        return JSONResponse(status_code=result.status_code, content=result.body)

    return router
