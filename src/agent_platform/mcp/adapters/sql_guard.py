"""Read-only SQL guard reused from `mcp-sql-agent` (MIT).

The whole point is that the model never gets to write: statements must be a single
SELECT/WITH, known write/DDL keywords are rejected outside string literals, tables are
restricted to an explicit allowlist, and a LIMIT is always present and clamped. The
connection opened by `open_read_only` is additionally `mode=ro` with `query_only` and
an SQLite authorizer, so the engine itself remains closed even if static validation
ever misses something.
"""

from __future__ import annotations

import re
import sqlite3
import urllib.parse
from collections.abc import Iterable
from pathlib import Path

DEFAULT_MAX_ROWS = 200

# Keywords that must never appear outside a string literal (reused from mcp-sql-agent).
FORBIDDEN_KEYWORDS = (
    "insert",
    "update",
    "delete",
    "drop",
    "alter",
    "create",
    "truncate",
    "replace",
    "attach",
    "detach",
    "pragma",
    "vacuum",
    "reindex",
    "grant",
    "revoke",
    "exec",
    "execute",
    "call",
    "load_extension",
)
_FORBIDDEN_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(word) for word in FORBIDDEN_KEYWORDS) + r")\b"
)
_STRING_LITERAL = re.compile(r"'(?:''|[^'])*'")
_LINE_COMMENT = re.compile(r"--[^\n]*")
_BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.S)
_TABLE_REF = re.compile(
    r'\b(?:from|join)\s+(?:"([^"]+)"|([a-z_][a-z0-9_]*))', re.IGNORECASE
)
_WITH_CTE = re.compile(
    r"\bwith\s+(?:recursive\s+)?([a-z_][a-z0-9_]*)\s*(?:\([^)]*\)\s*)?as\s*\(",
    re.IGNORECASE,
)
_NEXT_CTE = re.compile(
    r",\s*([a-z_][a-z0-9_]*)\s*(?:\([^)]*\)\s*)?as\s*\(", re.IGNORECASE
)


def _cte_names(bare: str) -> set[str]:
    names = {match.group(1).lower() for match in _WITH_CTE.finditer(bare)}
    names.update(match.group(1).lower() for match in _NEXT_CTE.finditer(bare))
    return names


class UnsafeQuery(ValueError):
    """Raised when a statement is not a bounded, allowlisted read-only SELECT."""


def _strip_literals(sql: str) -> str:
    """Blank out comments and string literals so keyword checks cannot be fooled."""
    out = _BLOCK_COMMENT.sub(" ", sql)
    out = _LINE_COMMENT.sub(" ", out)
    out = _STRING_LITERAL.sub("''", out)
    return out


def normalise(sql: str) -> str:
    """Collapse whitespace and drop trailing semicolons."""
    text = sql.strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return re.sub(r"\s+", " ", text)


def _allowed_set(allowed_tables: Iterable[str] | None) -> set[str] | None:
    if allowed_tables is None:
        return None
    allowed = {str(name).strip().strip('"').lower() for name in allowed_tables}
    if any(not name for name in allowed):
        raise ValueError("allowed_tables must contain non-empty table names")
    return allowed


def validate_read_only_sql(
    sql: str,
    *,
    max_rows: int = DEFAULT_MAX_ROWS,
    allowed_tables: Iterable[str] | None = None,
) -> str:
    """Return a safe statement with a clamped/appended LIMIT.

    Raises UnsafeQuery if the statement is not a read or touches a non-allowlisted table.
    """
    if isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows <= 0:
        raise ValueError("max_rows must be a positive integer")
    if not isinstance(sql, str) or not sql.strip():
        raise UnsafeQuery("empty statement")

    cleaned = normalise(sql)
    bare = _strip_literals(cleaned).lower()
    if not bare.strip():
        raise UnsafeQuery("empty statement")

    if ";" in bare:
        raise UnsafeQuery("only one statement per call")

    first = bare.split()[0]
    if first not in ("select", "with"):
        raise UnsafeQuery(
            f"statement must start with SELECT or WITH, got {first!r}"
        )

    forbidden = _FORBIDDEN_RE.search(bare)
    if forbidden:
        raise UnsafeQuery(f"{forbidden.group(0).upper()} is not allowed")
    if re.search(r"\binto\b", bare):
        raise UnsafeQuery("SELECT INTO is not allowed")

    for limit_match in re.finditer(r"\blimit\b", bare):
        tail = bare[limit_match.end() :]
        if not re.match(r"\s+\d+\b", tail):
            raise UnsafeQuery("LIMIT must use an integer literal")

    allowed = _allowed_set(allowed_tables)
    if allowed is not None:
        cte_names = _cte_names(bare)
        for match in _TABLE_REF.finditer(bare):
            table = (match.group(1) or match.group(2) or "").lower()
            if table in cte_names:
                continue
            if table not in allowed:
                raise UnsafeQuery(f"table {table!r} is not allowlisted")

    match = re.search(r"\blimit\s+(\d+)\b", bare)
    if match:
        if int(match.group(1)) > max_rows:
            cleaned = re.sub(
                r"(?i)\blimit\s+(\d+)\b",
                lambda item: (
                    f"LIMIT {max_rows}"
                    if int(item.group(1)) > max_rows
                    else item.group(0)
                ),
                cleaned,
            )
    else:
        cleaned = f"{cleaned} LIMIT {max_rows}"
    return cleaned


def open_read_only(
    db_path: str | Path, *, timeout_seconds: float = 1.0
) -> sqlite3.Connection:
    """Open SQLite with `mode=ro` and `query_only`; writes fail at the engine level."""
    path = Path(db_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"database not found: {path}")
    quoted = urllib.parse.quote(path.as_posix(), safe="/:")
    conn = sqlite3.connect(
        f"file:{quoted}?mode=ro",
        uri=True,
        timeout=max(0.1, min(float(timeout_seconds), 5.0)),
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def install_authorizer(conn: sqlite3.Connection, allowed_tables: Iterable[str]) -> None:
    """Restrict the connection to SELECTs that only read allowlisted tables."""
    allowed = _allowed_set(allowed_tables) or set()

    def authorizer(
        action: int,
        arg1: str | None,
        arg2: str | None,
        dbname: str | None,
        source: str | None,
    ) -> int:
        if action in (
            sqlite3.SQLITE_SELECT,
            sqlite3.SQLITE_FUNCTION,
            getattr(sqlite3, "SQLITE_RECURSIVE", 33),
        ):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            table = (arg1 or "").lower()
            return sqlite3.SQLITE_OK if not table or table in allowed else sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(authorizer)


def discover_user_tables(conn: sqlite3.Connection) -> frozenset[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type IN ('table', 'view') AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return frozenset(str(row[0]).lower() for row in rows)


__all__ = [
    "DEFAULT_MAX_ROWS",
    "FORBIDDEN_KEYWORDS",
    "UnsafeQuery",
    "discover_user_tables",
    "install_authorizer",
    "normalise",
    "open_read_only",
    "validate_read_only_sql",
]
