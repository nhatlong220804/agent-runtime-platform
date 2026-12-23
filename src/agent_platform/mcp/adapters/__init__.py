"""MCP tool adapters (M4-T04): protocol, deterministic fake and real stdio adapter."""

from .base import AdapterCallResult, ToolAdapter
from .fake import FakeToolAdapter
from .rag import RagToolAdapter
from .sql_guard import (
    UnsafeQuery,
    open_read_only,
    validate_read_only_sql,
)
from .stdio import StdioMcpAdapter, build_stdio_parameters

__all__ = [
    "AdapterCallResult",
    "FakeToolAdapter",
    "RagToolAdapter",
    "StdioMcpAdapter",
    "ToolAdapter",
    "UnsafeQuery",
    "build_stdio_parameters",
    "open_read_only",
    "validate_read_only_sql",
]
