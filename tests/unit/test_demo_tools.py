from __future__ import annotations

import pytest

from agent_platform.mcp.demo_server import (
    POLICY_DOCUMENTS,
    query_sql,
    search_policy,
)


def test_search_policy_returns_ranked_citations_for_late_fee():
    result = search_policy("late payment fee", k=2)
    assert result["query"] == "late payment fee"
    assert result["total_documents"] == len(POLICY_DOCUMENTS)
    items = result["items"]
    assert len(items) == 2
    assert items[0]["id"] == "POL-001"
    assert "5%" in items[0]["text"]
    assert items[0]["score"] >= items[1]["score"]


def test_search_policy_rejects_blank_query_and_clamps_k():
    with pytest.raises(ValueError):
        search_policy("   ")
    result = search_policy("card replacement", k=99)
    assert len(result["items"]) == 1
    assert result["items"][0]["id"] == "POL-003"


def test_query_sql_selects_deterministic_demo_rows_and_filters():
    result = query_sql("SELECT * FROM accounts WHERE days_past_due > 30 LIMIT 5")
    assert result["ok"] is True
    assert result["table"] == "accounts"
    assert result["row_count"] == 2
    ids = [row["account_id"] for row in result["rows"]]
    assert ids == ["ACC-1002", "ACC-1004"]
    ledger = query_sql("select account_id, late_fee_vnd from late_fee_ledger")
    assert ledger["table"] == "late_fee_ledger"
    assert ledger["row_count"] == 3


def test_query_sql_accepts_a_single_trailing_semicolon():
    result = query_sql("SELECT * FROM accounts WHERE days_past_due > 30;")
    assert result["row_count"] == 2
    assert [row["account_id"] for row in result["rows"]] == ["ACC-1002", "ACC-1004"]


def test_tool_schemas_expose_parameter_descriptions_to_the_model():
    from agent_platform.mcp.demo_server import server

    tools = {tool.name: tool for tool in server._tool_manager.list_tools()}
    sql_schema = tools["query_sql"].parameters["properties"]["sql"]
    assert "accounts" in sql_schema["description"]
    query_schema = tools["search_policy"].parameters["properties"]["query"]
    assert "policy corpus" in query_schema["description"]


def test_query_sql_rejects_writes_and_multiple_statements():
    for statement in (
        "DELETE FROM accounts",
        "SELECT * FROM accounts; DROP TABLE accounts",
        "SELECT * FROM accounts -- comment",
        "  ",
    ):
        with pytest.raises(ValueError):
            query_sql(statement)
