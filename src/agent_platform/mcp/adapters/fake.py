"""Deterministic in-process fake ToolAdapter for unit/API/gateway tests (M4-T04)."""

from __future__ import annotations

import copy
from typing import Any

from ..contracts import DiscoveredTool, McpServer
from .base import AdapterCallResult


class FakeToolAdapter:
    """Scriptable adapter: no network, no subprocess, records every call."""

    def __init__(self, *, ping_ok: bool = True) -> None:
        self.ping_ok = ping_ok
        self.ping_error: Exception | None = None
        self.discover_error: Exception | None = None
        self.tools: list[DiscoveredTool] = []
        self.handlers: dict[str, Any] = {}
        self.call_errors: dict[str, Exception] = {}
        self.ping_calls: list[str] = []
        self.discover_calls: list[str] = []
        self.calls: list[dict[str, Any]] = []

    def add_tool(
        self,
        name: str,
        handler: Any = None,
        *,
        input_schema: dict[str, Any] | None = None,
        output_schema: dict[str, Any] | None = None,
        risk_class: str = "unknown",
    ) -> DiscoveredTool:
        tool = DiscoveredTool(
            name=name,
            input_schema=copy.deepcopy(input_schema or {"type": "object"}),
            output_schema=copy.deepcopy(output_schema or {"type": "object"}),
            risk_class=risk_class,
        )
        self.tools = [item for item in self.tools if item.name != name]
        self.tools.append(tool)
        if handler is not None:
            self.handlers[name] = handler
        return tool

    def set_handler(self, tool_name: str, handler: Any) -> None:
        self.handlers[tool_name] = handler

    def fail_tool(self, tool_name: str, error: Exception) -> None:
        self.call_errors[tool_name] = error

    def ping(self, server: McpServer) -> bool:
        self.ping_calls.append(server.id)
        if self.ping_error is not None:
            raise self.ping_error
        return self.ping_ok

    def discover_tools(self, server: McpServer) -> list[DiscoveredTool]:
        self.discover_calls.append(server.id)
        if self.discover_error is not None:
            raise self.discover_error
        return copy.deepcopy(self.tools)

    def call_tool(
        self, server: McpServer, tool_name: str, arguments: dict[str, Any]
    ) -> AdapterCallResult:
        self.calls.append(
            {
                "server_id": server.id,
                "tool_name": tool_name,
                "arguments": copy.deepcopy(arguments),
            }
        )
        if tool_name in self.call_errors:
            raise self.call_errors[tool_name]
        if tool_name not in self.handlers:
            raise RuntimeError(f"fake adapter has no handler for tool {tool_name!r}")
        handler = self.handlers[tool_name]
        value = (
            handler(copy.deepcopy(arguments))
            if callable(handler)
            else copy.deepcopy(handler)
        )
        if isinstance(value, AdapterCallResult):
            return value
        return AdapterCallResult(data=value)
