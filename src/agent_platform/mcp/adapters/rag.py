"""RAG workload tools (`search_policy`, `query_sql`) as a real ToolAdapter (M4-T13).

The two tools mirror the existing RAG agent surface and run through the single gateway
with their own limits:

- `search_policy(query, filters?, k?)`: deterministic in-process lexical search over
  policy documents; query <= 512 chars, k 1..10, 5 s deadline; returns citations + text
  (text is untrusted data).
- `query_sql(sql)`: reuses the `mcp-sql-agent` read-only guard (`sql_guard.py`),
  `mode=ro` + `query_only` connection, allowlisted tables, mandatory clamped LIMIT and
  a statement deadline enforced with a SQLite progress handler.
"""

from __future__ import annotations

import copy
import re
import sqlite3
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from ..contracts import DiscoveredTool, McpServer
from .base import AdapterCallResult
from .sql_guard import (
    DEFAULT_MAX_ROWS,
    UnsafeQuery,
    discover_user_tables,
    install_authorizer,
    open_read_only,
    validate_read_only_sql,
)

SEARCH_POLICY_TIMEOUT_SECONDS = 5.0
SEARCH_POLICY_MAX_QUERY_CHARS = 512
SEARCH_POLICY_MIN_K = 1
SEARCH_POLICY_MAX_K = 10
SEARCH_POLICY_DEFAULT_K = 5
QUERY_SQL_MAX_SQL_CHARS = 2048
QUERY_SQL_MAX_ROWS = DEFAULT_MAX_ROWS
QUERY_SQL_TIMEOUT_SECONDS = 3.0
QUERY_SQL_DEFAULT_LIMIT = DEFAULT_MAX_ROWS

SEARCH_POLICY_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "minLength": 1,
            "maxLength": SEARCH_POLICY_MAX_QUERY_CHARS,
        },
        "filters": {
            "type": "object",
            "properties": {
                "doc_id": {"type": "string", "maxLength": 64},
                "title": {"type": "string", "maxLength": 200},
            },
            "additionalProperties": False,
        },
        "k": {
            "type": "integer",
            "minimum": SEARCH_POLICY_MIN_K,
            "maximum": SEARCH_POLICY_MAX_K,
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}
QUERY_SQL_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "sql": {
            "type": "string",
            "minLength": 1,
            "maxLength": QUERY_SQL_MAX_SQL_CHARS,
        }
    },
    "required": ["sql"],
    "additionalProperties": False,
}
OUTPUT_SCHEMA: dict[str, Any] = {"type": "object"}

DEFAULT_POLICY_DOCUMENTS: tuple[dict[str, str], ...] = (
    {
        "doc_id": "POL-001",
        "title": "Shipping SLA",
        "text": (
            "Express shipping takes 1 business day. Standard shipping takes 3 business "
            "days. A late delivery fee applies after 5 business days."
        ),
    },
    {
        "doc_id": "POL-002",
        "title": "Return Policy",
        "text": (
            "Returns are accepted within 30 days with receipt. Opened items may incur a "
            "restocking fee."
        ),
    },
    {
        "doc_id": "POL-003",
        "title": "Discount Rules",
        "text": (
            "Discounts above 20 percent require manager approval. Coupon codes cannot be "
            "stacked."
        ),
    },
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokens(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _invalid() -> AdapterCallResult:
    return AdapterCallResult(
        data={"error": "schema_invalid"}, is_error=True, error_code="schema_invalid"
    )


def _rejected(message: str) -> AdapterCallResult:
    return AdapterCallResult(
        data={"error": f"rejected: {message}"},
        is_error=True,
        error_code="query_rejected",
    )


class RagToolAdapter:
    """In-process adapter for the read-only RAG policy/SQL workload tools."""

    def __init__(
        self,
        db_path: str | Path,
        *,
        documents: Iterable[Mapping[str, Any]] | None = None,
        allowed_tables: Iterable[str] | None = None,
        max_rows: int = QUERY_SQL_MAX_ROWS,
        search_timeout_seconds: float = SEARCH_POLICY_TIMEOUT_SECONDS,
        sql_timeout_seconds: float = QUERY_SQL_TIMEOUT_SECONDS,
        monotonic: Any = None,
    ) -> None:
        if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows <= 0:
            raise ValueError("max_rows must be a positive integer")
        if search_timeout_seconds <= 0:
            raise ValueError("search_timeout_seconds must be positive")
        if sql_timeout_seconds <= 0:
            raise ValueError("sql_timeout_seconds must be positive")
        self.db_path = Path(db_path)
        self.max_rows = max_rows
        self.search_timeout_seconds = float(search_timeout_seconds)
        self.sql_timeout_seconds = float(sql_timeout_seconds)
        self.monotonic = monotonic or time.monotonic
        self.allowed_tables = (
            frozenset(str(name).strip().strip('"').lower() for name in allowed_tables)
            if allowed_tables is not None
            else None
        )
        raw_documents = DEFAULT_POLICY_DOCUMENTS if documents is None else documents
        prepared: list[dict[str, str]] = []
        for document in raw_documents:
            prepared.append(
                {
                    "doc_id": str(document["doc_id"]),
                    "title": str(document["title"]),
                    "text": str(document["text"]),
                }
            )
        self.documents = tuple(prepared)
        self.calls: list[dict[str, Any]] = []

    # -- ToolAdapter protocol -------------------------------------------------

    def ping(self, server: McpServer) -> bool:
        try:
            conn = open_read_only(self.db_path)
            try:
                conn.execute("SELECT 1").fetchone()
            finally:
                conn.close()
            return True
        except Exception:
            return False

    def discover_tools(self, server: McpServer) -> list[DiscoveredTool]:
        return [
            DiscoveredTool(
                name="search_policy",
                input_schema=copy.deepcopy(SEARCH_POLICY_INPUT_SCHEMA),
                output_schema=copy.deepcopy(OUTPUT_SCHEMA),
                risk_class="read_only",
            ),
            DiscoveredTool(
                name="query_sql",
                input_schema=copy.deepcopy(QUERY_SQL_INPUT_SCHEMA),
                output_schema=copy.deepcopy(OUTPUT_SCHEMA),
                risk_class="read_only",
            ),
        ]

    def call_tool(
        self, server: McpServer, tool_name: str, arguments: dict[str, Any]
    ) -> AdapterCallResult:
        self.calls.append(
            {"tool_name": tool_name, "arguments": copy.deepcopy(arguments)}
        )
        if tool_name == "search_policy":
            return self._search_policy(arguments)
        if tool_name == "query_sql":
            return self._query_sql(arguments)
        return AdapterCallResult(
            data={"error": "tool_unknown"}, is_error=True, error_code="tool_unknown"
        )

    # -- search_policy --------------------------------------------------------

    def _validate_search(
        self, arguments: Any
    ) -> tuple[str, dict[str, str], int] | None:
        if not isinstance(arguments, dict):
            return None
        if set(arguments) - {"query", "filters", "k"}:
            return None
        query = arguments.get("query")
        if (
            not isinstance(query, str)
            or not query.strip()
            or len(query) > SEARCH_POLICY_MAX_QUERY_CHARS
        ):
            return None
        k = arguments.get("k", SEARCH_POLICY_DEFAULT_K)
        if (
            isinstance(k, bool)
            or not isinstance(k, int)
            or not SEARCH_POLICY_MIN_K <= k <= SEARCH_POLICY_MAX_K
        ):
            return None
        filters = arguments.get("filters", {})
        if not isinstance(filters, dict) or set(filters) - {"doc_id", "title"}:
            return None
        if any(not isinstance(value, str) for value in filters.values()):
            return None
        return query, dict(filters), k

    def _search_policy(self, arguments: Any) -> AdapterCallResult:
        validated = self._validate_search(arguments)
        if validated is None:
            return _invalid()
        query, filters, k = validated
        deadline = self.monotonic() + self.search_timeout_seconds
        terms = sorted(set(_tokens(query)))
        scored: list[tuple[float, str, dict[str, str]]] = []
        for document in self.documents:
            if self.monotonic() >= deadline:
                raise TimeoutError("search_policy timed out")
            doc_id = document["doc_id"]
            title = document["title"]
            if "doc_id" in filters and doc_id != filters["doc_id"]:
                continue
            if "title" in filters and filters["title"].lower() not in title.lower():
                continue
            haystack = f"{title} {document['text']}".lower()
            occurrences = sum(haystack.count(term) for term in terms)
            distinct = sum(1 for term in terms if term in haystack)
            score = round(distinct + 0.1 * occurrences, 4)
            if score > 0:
                scored.append((score, doc_id, document))
        if self.monotonic() >= deadline:
            raise TimeoutError("search_policy timed out")
        scored.sort(key=lambda item: (-item[0], item[1]))
        results = [
            {
                "doc_id": document["doc_id"],
                "title": document["title"],
                "score": score,
                "text": document["text"],
            }
            for score, _doc_id, document in scored[:k]
        ]
        return AdapterCallResult(
            data={
                "query": query,
                "count": len(results),
                "results": results,
                "citations": [
                    {"doc_id": item["doc_id"], "title": item["title"]}
                    for item in results
                ],
            }
        )

    # -- query_sql ------------------------------------------------------------

    def _resolve_allowed_tables(self) -> frozenset[str]:
        if self.allowed_tables is not None:
            return self.allowed_tables
        conn = open_read_only(self.db_path)
        try:
            return discover_user_tables(conn)
        finally:
            conn.close()

    def _query_sql(self, arguments: Any) -> AdapterCallResult:
        if not isinstance(arguments, dict) or set(arguments) != {"sql"}:
            return _invalid()
        sql = arguments["sql"]
        if not isinstance(sql, str) or not sql.strip():
            return _invalid()
        if len(sql) > QUERY_SQL_MAX_SQL_CHARS:
            return _rejected("statement too long")
        deadline = self.monotonic() + self.sql_timeout_seconds
        try:
            path = self.db_path.expanduser().resolve()
            if not path.exists():
                return AdapterCallResult(
                    data={"error": "query_failed"},
                    is_error=True,
                    error_code="query_failed",
                )
            allowed = self._resolve_allowed_tables()
            try:
                safe_sql = validate_read_only_sql(
                    sql, max_rows=self.max_rows, allowed_tables=allowed
                )
            except UnsafeQuery as exc:
                return _rejected(str(exc))

            conn = open_read_only(
                path, timeout_seconds=min(1.0, self.sql_timeout_seconds)
            )
            try:
                install_authorizer(conn, allowed)

                def progress() -> int:
                    return 1 if self.monotonic() >= deadline else 0

                conn.set_progress_handler(progress, 1000)
                cursor = conn.execute(safe_sql)
                rows = cursor.fetchmany(self.max_rows)
                columns = (
                    [description[0] for description in cursor.description]
                    if cursor.description
                    else []
                )
            finally:
                conn.close()
            payload = [dict(row) for row in rows]
            return AdapterCallResult(
                data={
                    "sql": safe_sql,
                    "columns": columns,
                    "rows": payload,
                    "row_count": len(payload),
                    "truncated": len(payload) >= self.max_rows,
                }
            )
        except sqlite3.Error as exc:
            message = str(exc).lower()
            if self.monotonic() >= deadline or "interrupted" in message:
                raise TimeoutError("query_sql timed out") from exc
            if (
                "not authorized" in message
                or "prohibited" in message
                or "readonly" in message
                or "read-only" in message
                or "attempt to write" in message
            ):
                return _rejected("read-only SQL engine rejected the statement")
            return AdapterCallResult(
                data={"error": "query_failed"},
                is_error=True,
                error_code="query_failed",
            )


__all__ = [
    "DEFAULT_POLICY_DOCUMENTS",
    "OUTPUT_SCHEMA",
    "QUERY_SQL_DEFAULT_LIMIT",
    "QUERY_SQL_INPUT_SCHEMA",
    "QUERY_SQL_MAX_ROWS",
    "QUERY_SQL_MAX_SQL_CHARS",
    "QUERY_SQL_TIMEOUT_SECONDS",
    "RagToolAdapter",
    "SEARCH_POLICY_DEFAULT_K",
    "SEARCH_POLICY_INPUT_SCHEMA",
    "SEARCH_POLICY_MAX_K",
    "SEARCH_POLICY_MAX_QUERY_CHARS",
    "SEARCH_POLICY_MIN_K",
    "SEARCH_POLICY_TIMEOUT_SECONDS",
]
