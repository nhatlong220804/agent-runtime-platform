"""MCP registry contracts shared by repository, registry service, API and adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol


class ServerHealth(StrEnum):
    CONNECTED = "connected"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"


class ServerTransport(StrEnum):
    STDIO = "stdio"
    STREAMABLE_HTTP = "streamable_http"


@dataclass(frozen=True)
class McpServer:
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


@dataclass(frozen=True)
class ToolDefinition:
    id: str
    server_id: str
    name: str
    version: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    schema_hash: str
    risk_class: str
    created_at: datetime


@dataclass(frozen=True)
class DiscoveredTool:
    name: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    risk_class: str = "unknown"


class McpAdapter(Protocol):
    """Minimal discovery/health surface; M4-T04 extends this into a full ToolAdapter."""

    def ping(self, server: McpServer) -> bool: ...

    def discover_tools(self, server: McpServer) -> list[DiscoveredTool]: ...


@dataclass(frozen=True)
class ToolCall:
    id: str
    run_id: str
    attempt_token: str
    step: int
    tool_name: str
    tool_version: str
    args_hash: str
    args_summary: dict[str, Any]
    status: str
    policy_rule_id: str | None
    reason_code: str | None
    started_at: datetime | None
    finished_at: datetime | None
    latency_ms: int | None
    output_bytes: int | None
    result_summary: dict[str, Any] | None
    error_code: str | None
    audit_id: str | None
    approval_id: str | None = None


@dataclass(frozen=True)
class AuditEvent:
    id: str
    ts: datetime
    actor: str
    run_id: str | None
    attempt_token: str | None
    action: str
    tool_name: str | None
    tool_version: str | None
    decision: str | None
    reason_code: str | None
    approval_id: str | None
    latency_ms: int | None
    meta: dict[str, Any]
