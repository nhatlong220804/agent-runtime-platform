"""MCP server/tool registry API (M4-T03)."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..mcp.contracts import McpServer, ToolDefinition
from ..mcp.registry import McpRegistry

ENV_REF_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class McpServerCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    transport: Literal["stdio", "streamable_http"]
    endpoint: str = Field(min_length=1, max_length=1024)
    version: str = Field(min_length=1, max_length=64)
    env_refs: list[str] = Field(default_factory=list, max_length=64)
    description: str | None = Field(default=None, max_length=500)

    @field_validator("name", "endpoint", "version")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("env_refs")
    @classmethod
    def validate_env_refs(cls, value: list[str]) -> list[str]:
        for ref in value:
            if not ENV_REF_PATTERN.fullmatch(ref):
                raise ValueError("env_refs must contain environment variable names only")
        return value


class McpServerOut(BaseModel):
    id: str
    name: str
    transport: str
    endpoint: str
    version: str
    env_refs: list[str]
    description: str | None
    health: str
    health_checked_at: datetime | None
    created_at: datetime


class McpServerListOut(BaseModel):
    items: list[McpServerOut]
    count: int


class ToolDefinitionOut(BaseModel):
    id: str
    server_id: str
    name: str
    version: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    schema_hash: str
    risk_class: str
    created_at: datetime


class ToolDiscoverOut(BaseModel):
    server: McpServerOut
    tools: list[ToolDefinitionOut]
    count: int


class ToolListOut(BaseModel):
    items: list[ToolDefinitionOut]
    count: int


def to_mcp_server_out(server: McpServer) -> McpServerOut:
    return McpServerOut(
        id=server.id,
        name=server.name,
        transport=server.transport,
        endpoint=server.endpoint,
        version=server.version,
        env_refs=list(server.env_refs),
        description=server.description,
        health=server.health,
        health_checked_at=server.health_checked_at,
        created_at=server.created_at,
    )


def to_tool_definition_out(tool: ToolDefinition) -> ToolDefinitionOut:
    return ToolDefinitionOut(
        id=tool.id,
        server_id=tool.server_id,
        name=tool.name,
        version=tool.version,
        input_schema=tool.input_schema,
        output_schema=tool.output_schema,
        schema_hash=tool.schema_hash,
        risk_class=tool.risk_class,
        created_at=tool.created_at,
    )


def build_mcp_router(*, registry: McpRegistry) -> APIRouter:
    router = APIRouter()

    @router.post("/mcp/servers", response_model=McpServerOut, status_code=201)
    def register_server(payload: McpServerCreateRequest) -> McpServerOut:
        server = registry.register_server(
            name=payload.name,
            transport=payload.transport,
            endpoint=payload.endpoint,
            version=payload.version,
            env_refs=payload.env_refs,
            description=payload.description,
        )
        return to_mcp_server_out(server)

    @router.get("/mcp/servers", response_model=McpServerListOut)
    def list_servers() -> McpServerListOut:
        servers = registry.list_servers()
        return McpServerListOut(
            items=[to_mcp_server_out(server) for server in servers],
            count=len(servers),
        )

    @router.post("/mcp/servers/{server_id}/discover", response_model=ToolDiscoverOut)
    def discover_server(server_id: str) -> ToolDiscoverOut:
        tools = registry.discover_server(server_id)
        server = registry.get_server(server_id)
        return ToolDiscoverOut(
            server=to_mcp_server_out(server),
            tools=[to_tool_definition_out(tool) for tool in tools],
            count=len(tools),
        )

    @router.post("/mcp/servers/{server_id}/health", response_model=McpServerOut)
    def ping_server(server_id: str) -> McpServerOut:
        return to_mcp_server_out(registry.ping_server(server_id))

    @router.get("/tools", response_model=ToolListOut)
    def list_tools(
        server: str | None = Query(default=None),
        name: str | None = Query(default=None),
    ) -> ToolListOut:
        tools = registry.list_tools(server=server, name=name)
        return ToolListOut(
            items=[to_tool_definition_out(tool) for tool in tools],
            count=len(tools),
        )

    return router
