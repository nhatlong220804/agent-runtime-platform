"""Real MCP stdio adapter built on the pinned mcp Python SDK (M4-T04).

Each operation spawns the configured stdio command, performs the MCP initialize handshake,
calls the SDK and exits (short-lived subprocess; startup cost measured by later workload tests).
Only environment variable NAMES from `env_refs` are forwarded from the parent environment; secret
values are never stored in the database or logs.
"""

from __future__ import annotations

import asyncio
import os
import shlex
from collections.abc import Mapping
from typing import Any

from mcp import ClientSession, StdioServerParameters, stdio_client, types
from mcp.client.stdio import get_default_environment

from ..contracts import DiscoveredTool, McpServer
from .base import AdapterCallResult

DEFAULT_TIMEOUT_SECONDS = 10.0


def build_stdio_parameters(
    server: McpServer, *, environ: Mapping[str, str] | None = None
) -> StdioServerParameters:
    """Translate a registered stdio server into SDK parameters without leaking secrets."""
    if server.transport != "stdio":
        raise ValueError(f"stdio adapter only supports stdio transport, got {server.transport!r}")
    try:
        parts = shlex.split(server.endpoint)
    except ValueError as exc:
        raise ValueError(f"invalid stdio endpoint: {exc}") from exc
    if not parts:
        raise ValueError("stdio endpoint must contain a command")
    if not server.env_refs:
        env: dict[str, str] | None = None
    else:
        source = os.environ if environ is None else environ
        base = dict(get_default_environment())
        for key in list(base):
            if key in source:
                base[key] = source[key]
        for name in server.env_refs:
            if name in source:
                base[name] = source[name]
        env = base
    return StdioServerParameters(command=parts[0], args=parts[1:], env=env)


def _normalize_content(result: types.CallToolResult) -> Any:
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    blocks: list[dict[str, Any]] = []
    for block in getattr(result, "content", None) or []:
        block_type = getattr(block, "type", None)
        if block_type == "text":
            blocks.append({"type": "text", "text": getattr(block, "text", "")})
        elif hasattr(block, "model_dump"):
            blocks.append(block.model_dump(mode="json"))
    if not blocks:
        return None
    if len(blocks) == 1:
        return blocks[0]
    return {"content": blocks}


class StdioMcpAdapter:
    def __init__(self, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.timeout_seconds = timeout_seconds

    async def _ping(self, server: McpServer) -> bool:
        params = build_stdio_parameters(server)
        async with stdio_client(params) as (read, write):
            async with ClientSession(
                read, write, read_timeout_seconds=self.timeout_seconds
            ) as session:
                await session.initialize()
                await session.send_ping()
                return True

    def ping(self, server: McpServer) -> bool:
        try:
            return bool(asyncio.run(self._ping(server)))
        except Exception:
            return False

    async def _discover(self, server: McpServer) -> list[DiscoveredTool]:
        params = build_stdio_parameters(server)
        async with stdio_client(params) as (read, write):
            async with ClientSession(
                read, write, read_timeout_seconds=self.timeout_seconds
            ) as session:
                await session.initialize()
                discovered: list[DiscoveredTool] = []
                cursor: str | None = None
                while True:
                    if cursor is None:
                        result = await session.list_tools()
                    else:
                        result = await session.list_tools(
                            params=types.PaginatedRequestParams(cursor=cursor)
                        )
                    for tool in result.tools:
                        input_schema = (
                            tool.input_schema if isinstance(tool.input_schema, dict) else {}
                        )
                        output_schema = (
                            tool.output_schema if isinstance(tool.output_schema, dict) else {}
                        )
                        discovered.append(
                            DiscoveredTool(
                                name=tool.name,
                                input_schema=input_schema,
                                output_schema=output_schema,
                                risk_class="unknown",
                            )
                        )
                    cursor = getattr(result, "next_cursor", None)
                    if not cursor:
                        break
                return discovered

    def discover_tools(self, server: McpServer) -> list[DiscoveredTool]:
        return asyncio.run(self._discover(server))

    async def _call(
        self, server: McpServer, tool_name: str, arguments: dict[str, Any]
    ) -> AdapterCallResult:
        params = build_stdio_parameters(server)
        async with stdio_client(params) as (read, write):
            async with ClientSession(
                read, write, read_timeout_seconds=self.timeout_seconds
            ) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments or {})
        if not isinstance(result, types.CallToolResult):
            return AdapterCallResult(
                data=None, is_error=True, error_code="malformed_reply"
            )
        is_error = bool(result.is_error)
        return AdapterCallResult(
            data=_normalize_content(result),
            is_error=is_error,
            error_code="tool_error" if is_error else None,
        )

    def call_tool(
        self, server: McpServer, tool_name: str, arguments: dict[str, Any]
    ) -> AdapterCallResult:
        return asyncio.run(self._call(server, tool_name, arguments))
