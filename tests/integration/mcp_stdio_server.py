"""Minimal real MCP stdio server fixture for the M4-T04 integration test (SDK based)."""

from __future__ import annotations

from mcp.server import MCPServer

server = MCPServer(name="mcp-stdio-fixture", version="1.0.0")


@server.tool()
def search_policy(query: str, k: int = 3) -> dict[str, object]:
    """Return deterministic policy citations (fixture, read-only)."""
    count = max(1, min(k, 3))
    return {
        "query": query,
        "items": [
            {"id": f"doc-{index}", "text": f"{query} policy excerpt {index}"}
            for index in range(1, count + 1)
        ],
    }


@server.tool()
def query_sql(sql: str) -> dict[str, object]:
    """Return deterministic read-only rows (fixture)."""
    return {"ok": True, "rows": [{"value": 42}], "sql": sql}


if __name__ == "__main__":
    server.run(transport="stdio")
