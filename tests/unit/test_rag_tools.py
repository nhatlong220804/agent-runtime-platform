"""M4-T13 unit tests: read-only SQL guard and RAG workload adapter limits."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from agent_platform.mcp.adapters.base import ToolAdapter
from agent_platform.mcp.adapters.rag import (
    QUERY_SQL_MAX_SQL_CHARS,
    SEARCH_POLICY_MAX_K,
    SEARCH_POLICY_MAX_QUERY_CHARS,
    RagToolAdapter,
)
from agent_platform.mcp.adapters.sql_guard import (
    UnsafeQuery,
    open_read_only,
    validate_read_only_sql,
)
from agent_platform.mcp.contracts import McpServer


def _server() -> McpServer:
    return McpServer(
        id="00000000-0000-0000-0000-000000000013",
        name="rag-workload",
        transport="stdio",
        endpoint="in-process://rag-workload",
        version="1.0.0",
        env_refs=[],
        description=None,
        health="connected",
        health_checked_at=None,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def _seed_db(tmp_path) -> str:
    db_path = tmp_path / "workload.db"
    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT, tier TEXT);
        CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER, amount INTEGER);
        CREATE TABLE internal_notes (id INTEGER PRIMARY KEY, secret TEXT);
        INSERT INTO customers VALUES (1, 'An', 'gold'), (2, 'Binh', 'silver');
        INSERT INTO orders VALUES (10, 1, 120), (11, 1, 75), (12, 2, 40);
        INSERT INTO internal_notes VALUES (1, 'do-not-read');
        """
    )
    conn.commit()
    conn.close()
    return str(db_path)


def test_sql_guard_reuses_mcp_sql_agent_rules_and_clamps_limit():
    allowed_tables = {"orders", "customers"}
    for sql in (
        "SELECT id FROM orders",
        "select id from orders where amount > 10;",
        "SELECT * FROM orders WHERE tier = 'delete'",
        "WITH totals AS (SELECT customer_id, SUM(amount) c FROM orders GROUP BY customer_id) "
        "SELECT * FROM totals",
    ):
        safe = validate_read_only_sql(
            sql, max_rows=50, allowed_tables=allowed_tables
        )
        assert safe.lower().startswith(("select", "with"))
        assert "limit" in safe.lower()
        assert ";" not in safe

    clamped = validate_read_only_sql(
        "SELECT id FROM orders LIMIT 9999", max_rows=50, allowed_tables=allowed_tables
    )
    assert clamped.lower().endswith("limit 50")
    appended = validate_read_only_sql(
        "SELECT id FROM orders", max_rows=75, allowed_tables=allowed_tables
    )
    assert appended.lower().endswith("limit 75")

    for bad in (
        "",
        "   ",
        "DROP TABLE orders",
        "DELETE FROM orders",
        "UPDATE orders SET amount = 0",
        "INSERT INTO orders VALUES (99, 1, 1)",
        "CREATE TABLE x (a int)",
        "PRAGMA table_info(orders)",
        "ATTACH DATABASE 'other.db' AS other",
        "SELECT * FROM orders; DROP TABLE orders",
        "SELECT * FROM orders WHERE 1=1; delete from orders",
        "SELECT * INTO backup FROM orders",
        "SELECT * FROM internal_notes",
    ):
        with pytest.raises(UnsafeQuery):
            validate_read_only_sql(bad, allowed_tables=allowed_tables)

    keyword = validate_read_only_sql(
        "SELECT id FROM orders WHERE amount > 10 OR customer_id = 2",
        allowed_tables=allowed_tables,
    )
    assert "limit 200" in keyword.lower()


def test_open_read_only_connection_refuses_writes(tmp_path):
    db_path = _seed_db(tmp_path)
    conn = open_read_only(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("DELETE FROM orders")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE orders SET amount = 0")
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO orders VALUES (99, 1, 1)")
    finally:
        conn.close()
    with sqlite3.connect(db_path) as check:
        assert check.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3


def test_adapter_ping_discover_and_schema_limits(tmp_path):
    db_path = _seed_db(tmp_path)
    adapter = RagToolAdapter(
        db_path=db_path, allowed_tables={"orders", "customers"}
    )
    assert isinstance(adapter, ToolAdapter)
    server = _server()
    assert adapter.ping(server) is True

    tools = {tool.name: tool for tool in adapter.discover_tools(server)}
    assert set(tools) == {"search_policy", "query_sql"}
    search = tools["search_policy"]
    assert search.risk_class == "read_only"
    query_props = search.input_schema["properties"]
    assert query_props["query"]["maxLength"] == SEARCH_POLICY_MAX_QUERY_CHARS == 512
    assert query_props["k"]["minimum"] == 1
    assert query_props["k"]["maximum"] == SEARCH_POLICY_MAX_K == 10
    assert search.input_schema["required"] == ["query"]
    assert search.input_schema["additionalProperties"] is False
    sql_schema = tools["query_sql"].input_schema
    assert sql_schema["properties"]["sql"]["maxLength"] == QUERY_SQL_MAX_SQL_CHARS
    assert sql_schema["required"] == ["sql"]
    assert tools["query_sql"].risk_class == "read_only"

    missing = RagToolAdapter(db_path=tmp_path / "missing.db")
    assert missing.ping(server) is False


def test_search_policy_returns_deterministic_citations_and_enforces_limits(tmp_path):
    db_path = _seed_db(tmp_path)
    adapter = RagToolAdapter(
        db_path=db_path, allowed_tables={"orders", "customers"}
    )
    server = _server()

    result = adapter.call_tool(
        server, "search_policy", {"query": "late delivery fee", "k": 2}
    )
    assert result.is_error is False
    data = result.data
    assert data["query"] == "late delivery fee"
    assert data["count"] == len(data["results"]) == len(data["citations"]) >= 1
    top = data["results"][0]
    assert top["doc_id"] == "POL-001"
    assert "late delivery fee" in top["text"].lower()
    assert top["title"] and top["score"] > 0
    assert data["citations"][0] == {"doc_id": "POL-001", "title": top["title"]}
    assert result == adapter.call_tool(
        server, "search_policy", {"query": "late delivery fee", "k": 2}
    )

    filtered = adapter.call_tool(
        server,
        "search_policy",
        {"query": "return", "filters": {"doc_id": "POL-002"}},
    )
    assert filtered.is_error is False
    assert [item["doc_id"] for item in filtered.data["results"]] == ["POL-002"]

    for bad_arguments in (
        {"query": "x" * (SEARCH_POLICY_MAX_QUERY_CHARS + 1)},
        {"query": "late fee", "k": 0},
        {"query": "late fee", "k": SEARCH_POLICY_MAX_K + 1},
        {"query": "late fee", "k": True},
        {"query": "late fee", "filters": {"unknown": "x"}},
        {"query": 123},
        {"query": "late fee", "extra": True},
    ):
        bad = adapter.call_tool(server, "search_policy", bad_arguments)
        assert bad.is_error is True
        assert bad.error_code == "schema_invalid"

    unknown = adapter.call_tool(server, "missing_tool", {})
    assert unknown.is_error is True and unknown.error_code == "tool_unknown"

    ticks = iter([0.0, 6.0, 6.0, 6.0, 6.0])
    slow = RagToolAdapter(
        db_path=db_path,
        allowed_tables={"orders", "customers"},
        search_timeout_seconds=5.0,
        monotonic=lambda: next(ticks, 6.0),
    )
    with pytest.raises(TimeoutError):
        slow.call_tool(server, "search_policy", {"query": "late delivery fee"})


def test_query_sql_enforces_guard_allowlist_limit_and_errors(tmp_path):
    db_path = _seed_db(tmp_path)
    adapter = RagToolAdapter(
        db_path=db_path,
        allowed_tables={"orders", "customers"},
        max_rows=2,
        sql_timeout_seconds=1.0,
    )
    server = _server()

    result = adapter.call_tool(
        server, "query_sql", {"sql": "SELECT id, amount FROM orders ORDER BY id"}
    )
    assert result.is_error is False
    data = result.data
    assert data["columns"] == ["id", "amount"]
    assert data["row_count"] == 2 == len(data["rows"])
    assert data["truncated"] is True
    assert data["sql"].lower().endswith("limit 2")

    for sql in (
        "DELETE FROM orders",
        "UPDATE orders SET amount = 0",
        "INSERT INTO orders VALUES (99, 1, 1)",
        "DROP TABLE orders",
        "SELECT id FROM orders; DELETE FROM orders",
        "SELECT * FROM internal_notes",
        "PRAGMA table_info(orders)",
        "x" * (QUERY_SQL_MAX_SQL_CHARS + 1),
    ):
        rejected = adapter.call_tool(server, "query_sql", {"sql": sql})
        assert rejected.is_error is True
        assert rejected.error_code == "query_rejected", sql

    failed = adapter.call_tool(
        server, "query_sql", {"sql": "SELECT missing_column FROM orders"}
    )
    assert failed.is_error is True and failed.error_code == "query_failed"
    unknown_table = adapter.call_tool(
        server, "query_sql", {"sql": "SELECT * FROM missing"}
    )
    assert unknown_table.is_error is True
    assert unknown_table.error_code == "query_rejected"

    for bad_arguments in ({"sql": 123}, {}, {"sql": "SELECT 1", "extra": 1}):
        bad = adapter.call_tool(server, "query_sql", bad_arguments)
        assert bad.is_error is True and bad.error_code == "schema_invalid"

    with sqlite3.connect(db_path) as check:
        assert check.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3
        assert check.execute("SELECT SUM(amount) FROM orders").fetchone()[0] == 235


def test_query_sql_statement_timeout_and_engine_guards(tmp_path, monkeypatch):
    db_path = _seed_db(tmp_path)
    server = _server()
    slow = RagToolAdapter(
        db_path=db_path,
        allowed_tables={"orders", "customers"},
        sql_timeout_seconds=0.02,
    )
    heavy = (
        "WITH RECURSIVE cnt(x) AS ("
        "SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 50000000"
        ") SELECT SUM(x) FROM cnt"
    )
    with pytest.raises(TimeoutError):
        slow.call_tool(server, "query_sql", {"sql": heavy})

    # Defense in depth: even if the static guard misses, SQLite's read-only
    # connection and authorizer keep writes and non-allowlisted tables closed.
    adapter = RagToolAdapter(db_path=db_path, allowed_tables={"orders"})
    monkeypatch.setattr(
        "agent_platform.mcp.adapters.rag.validate_read_only_sql",
        lambda sql, **kwargs: sql,
    )
    write = adapter.call_tool(server, "query_sql", {"sql": "DELETE FROM orders"})
    assert write.is_error is True
    assert write.error_code == "query_rejected"
    hidden = adapter.call_tool(server, "query_sql", {"sql": "SELECT * FROM internal_notes"})
    assert hidden.is_error is True
    assert hidden.error_code == "query_rejected"
    with sqlite3.connect(db_path) as check:
        assert check.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 3
