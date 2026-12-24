"""Demo MCP stdio server with deterministic, read-only banking tools (M7-T03).

Exposes two tools over the real MCP stdio protocol:

- `search_policy(query, k=3)` — keyword search over a small built-in policy corpus.
- `query_sql(sql)` — read-only SELECT over a deterministic in-memory demo ledger.

The corpus and ledger are local fixtures used to demonstrate the transparent agent trace
(model -> tool request -> policy/ToolGateway -> tool result). This is not a real banking
data source. Run with `python -m agent_platform.mcp.demo_server`.
"""

from __future__ import annotations

import re
from typing import Annotated

from mcp.server import MCPServer
from pydantic import Field

server = MCPServer(name="agent-platform-demo-tools", version="1.1.0")

POLICY_DOCUMENTS: tuple[dict[str, str], ...] = (
    {
        "id": "POL-001",
        "title": "Late payment fee",
        "text": (
            "A late payment fee of 5% of the outstanding minimum payment applies after the "
            "due date, capped at 500,000 VND per statement cycle. A 3 calendar day grace "
            "period applies before the fee is charged."
        ),
    },
    {
        "id": "POL-002",
        "title": "Credit limit increase",
        "text": (
            "A credit limit increase requires at least 6 months of account history and a "
            "clean repayment record for the last 3 statement cycles."
        ),
    },
    {
        "id": "POL-003",
        "title": "Card replacement",
        "text": (
            "A lost or damaged card can be replaced within 5 business days. The replacement "
            "fee is 100,000 VND unless the card was compromised at a merchant."
        ),
    },
    {
        "id": "POL-004",
        "title": "Disputed charge",
        "text": (
            "A disputed charge must be reported within 60 days of the statement date. "
            "Provisional credit is applied within 10 business days while the dispute is "
            "investigated."
        ),
    },
)

ACCOUNTS: tuple[dict[str, object], ...] = (
    {
        "account_id": "ACC-1001",
        "customer": "Nguyen An",
        "balance_vnd": 12_400_000,
        "days_past_due": 0,
    },
    {
        "account_id": "ACC-1002",
        "customer": "Tran Binh",
        "balance_vnd": 4_800_000,
        "days_past_due": 42,
    },
    {
        "account_id": "ACC-1003",
        "customer": "Le Chi",
        "balance_vnd": 27_900_000,
        "days_past_due": 15,
    },
    {
        "account_id": "ACC-1004",
        "customer": "Pham Dung",
        "balance_vnd": 1_250_000,
        "days_past_due": 61,
    },
)

LATE_FEE_LEDGER: tuple[dict[str, object], ...] = (
    {
        "account_id": "ACC-1002",
        "minimum_payment_vnd": 1_000_000,
        "late_fee_vnd": 50_000,
        "days_past_due": 42,
    },
    {
        "account_id": "ACC-1003",
        "minimum_payment_vnd": 2_000_000,
        "late_fee_vnd": 100_000,
        "days_past_due": 15,
    },
    {
        "account_id": "ACC-1004",
        "minimum_payment_vnd": 1_250_000,
        "late_fee_vnd": 62_500,
        "days_past_due": 61,
    },
)

_LIMIT_PATTERN = re.compile(r"\blimit\s+(\d+)\b", re.IGNORECASE)


def _tokens(text: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]+", text.lower()) if len(token) > 2}


def search_policy(
    query: Annotated[
        str,
        Field(
            description=(
                "Keywords to search in the demo policy corpus, e.g. 'late payment fee', "
                "'card replacement', 'disputed charge', 'credit limit increase'."
            )
        ),
    ],
    k: Annotated[
        int, Field(description="Maximum number of policy citations to return (1-5).")
    ] = 3,
) -> dict[str, object]:
    """Search the built-in demo policy corpus and return matching citations."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query must be a non-blank string")
    try:
        count = int(k)
    except (TypeError, ValueError) as exc:
        raise ValueError("k must be an integer") from exc
    count = max(1, min(count, 5))
    wanted = _tokens(query)
    scored: list[tuple[int, dict[str, str]]] = []
    for document in POLICY_DOCUMENTS:
        haystack = _tokens(f"{document['title']} {document['text']}")
        score = len(wanted & haystack)
        if score > 0:
            scored.append((score, document))
    scored.sort(key=lambda item: (-item[0], item[1]["id"]))
    items = [
        {
            "id": document["id"],
            "title": document["title"],
            "text": document["text"],
            "score": score,
        }
        for score, document in scored[:count]
    ]
    return {
        "query": query.strip(),
        "items": items,
        "total_documents": len(POLICY_DOCUMENTS),
        "source": "built-in demo policy corpus",
    }


def query_sql(
    sql: Annotated[
        str,
        Field(
            description=(
                "One read-only SELECT statement. Demo tables: "
                "accounts(account_id, customer, balance_vnd, days_past_due) and "
                "late_fee_ledger(account_id, minimum_payment_vnd, late_fee_vnd, days_past_due). "
                "Example: SELECT * FROM accounts WHERE days_past_due > 30"
            )
        ),
    ],
) -> dict[str, object]:
    """Run a bounded read-only SELECT over the deterministic demo ledger."""
    if not isinstance(sql, str) or not sql.strip():
        raise ValueError("sql must be a non-blank string")
    statement = sql.strip()
    if statement.endswith(";"):
        statement = statement[:-1].rstrip()
    lowered = statement.lower()
    if not (lowered.startswith("select") or lowered.startswith("with")):
        raise ValueError("only read-only SELECT statements are allowed")
    forbidden_fragments = (
        ";",
        "--",
        " insert ",
        " update ",
        " delete ",
        " drop ",
        " alter ",
        " truncate ",
    )
    for forbidden in forbidden_fragments:
        if forbidden in lowered:
            raise ValueError("only a single read-only SELECT statement is allowed")
    limit = 10
    match = _LIMIT_PATTERN.search(statement)
    if match is not None:
        limit = max(1, min(int(match.group(1)), 50))
    if "late_fee" in lowered or "minimum_payment" in lowered:
        columns = ["account_id", "minimum_payment_vnd", "late_fee_vnd", "days_past_due"]
        rows = [dict(row) for row in LATE_FEE_LEDGER]
        table = "late_fee_ledger"
    else:
        columns = ["account_id", "customer", "balance_vnd", "days_past_due"]
        rows = [dict(row) for row in ACCOUNTS]
        table = "accounts"
    if "past_due" in lowered:
        threshold_match = re.search(r"days_past_due\s*>\s*(\d+)", lowered)
        if threshold_match is not None:
            threshold = int(threshold_match.group(1))
            rows = [row for row in rows if int(row["days_past_due"]) > threshold]
    rows = rows[:limit]
    return {
        "ok": True,
        "table": table,
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
        "sql": statement,
        "note": "deterministic demo dataset, not a real database",
    }


server.add_tool(search_policy, name="search_policy")
server.add_tool(query_sql, name="query_sql")


if __name__ == "__main__":
    server.run(transport="stdio")
