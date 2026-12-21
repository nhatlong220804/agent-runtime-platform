"""M4-T04 ToolAdapter protocol and normalized call result."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from ..contracts import DiscoveredTool, McpServer


@dataclass(frozen=True)
class AdapterCallResult:
    """Adapter-level result; the gateway (M4-T05/T06) wraps this in the tool envelope."""

    data: Any
    is_error: bool = False
    error_code: str | None = None


@runtime_checkable
class ToolAdapter(Protocol):
    """Single adapter contract implemented by the fake and real MCP adapters."""

    def ping(self, server: McpServer) -> bool: ...

    def discover_tools(self, server: McpServer) -> list[DiscoveredTool]: ...

    def call_tool(
        self, server: McpServer, tool_name: str, arguments: dict[str, Any]
    ) -> AdapterCallResult: ...
