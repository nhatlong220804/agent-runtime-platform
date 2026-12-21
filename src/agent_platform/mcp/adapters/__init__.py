"""MCP tool adapters (M4-T04): protocol, deterministic fake and real stdio adapter."""

from .base import AdapterCallResult, ToolAdapter
from .fake import FakeToolAdapter
from .stdio import StdioMcpAdapter, build_stdio_parameters

__all__ = [
    "AdapterCallResult",
    "FakeToolAdapter",
    "StdioMcpAdapter",
    "ToolAdapter",
    "build_stdio_parameters",
]
