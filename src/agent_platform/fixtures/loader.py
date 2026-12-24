"""Loader for the RAG project's golden question set (M5-T03).

Source of truth: sibling `projects/02-rag-agent/eval/golden.jsonl` (golden set v2, 150
questions per that project's ADR 007). A verbatim LF-normalized snapshot ships in this package
at `data/rag_banking_golden_v2.jsonl` (SHA-256
`e434d01cc65e482eeb8712b9927b8d03333c065974c293741e52abc4c88df0bb`) so the API/worker image
does not depend on the sibling checkout. Set `RAG_GOLDEN_PATH` (or pass `path=`) to load
another JSONL file; each non-empty line must be a JSON object with a non-empty `question`.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from ..domain.errors import InvalidRequest
from .contracts import FixtureInput

GOLDEN_SOURCE = "rag-banking-assistant"
GOLDEN_FILE_NAME = "rag_banking_golden_v2.jsonl"
DEFAULT_GOLDEN_PATH = Path(__file__).resolve().parent / "data" / GOLDEN_FILE_NAME
SUBSETS = ("all", "smoke", "dev", "held-out", "answerable", "unanswerable")
SMOKE_POSITIONS = (0, 2, 5, 12, 15)


def _resolve_path(path: str | Path | None) -> Path:
    if path is not None:
        return Path(path)
    override = os.environ.get("RAG_GOLDEN_PATH")
    if override:
        return Path(override)
    return DEFAULT_GOLDEN_PATH


def golden_snapshot_sha256(path: str | Path | None = None) -> str:
    target = _resolve_path(path)
    if not target.exists():
        raise InvalidRequest(f"golden fixture file not found: {target}")
    return hashlib.sha256(target.read_bytes()).hexdigest()


def _select(rows: list[FixtureInput], subset: str) -> list[FixtureInput]:
    if subset == "all":
        return rows
    if subset == "smoke":
        if len(rows) <= len(SMOKE_POSITIONS):
            return rows
        return [rows[index] for index in SMOKE_POSITIONS if index < len(rows)]
    if subset == "dev":
        return [row for row in rows if row.payload.get("split") == "dev"]
    if subset == "held-out":
        return [row for row in rows if row.payload.get("split") == "held-out"]
    if subset == "answerable":
        return [row for row in rows if row.payload.get("type") != "unanswerable"]
    if subset == "unanswerable":
        return [row for row in rows if row.payload.get("type") == "unanswerable"]
    raise InvalidRequest(f"unknown fixture subset: {subset!r}")


def load_golden_fixtures(
    subset: str = "all", *, path: str | Path | None = None
) -> list[FixtureInput]:
    """Load golden rows as fixtures named `q-001`, `q-002`, ... by source line number."""
    if not isinstance(subset, str) or subset not in SUBSETS:
        raise InvalidRequest(f"subset must be one of: {', '.join(SUBSETS)}")
    target = _resolve_path(path)
    if not target.exists():
        if path is None:
            raise InvalidRequest(f"golden fixture file not found: {target}")
        return []
    try:
        text = target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InvalidRequest(f"cannot read golden fixture file: {exc}") from exc

    rows: list[FixtureInput] = []
    for lineno, raw_line in enumerate(text.splitlines(), start=1):
        if not raw_line.strip():
            continue
        try:
            payload: Any = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise InvalidRequest(f"golden line {lineno}: invalid JSON") from exc
        if not isinstance(payload, dict):
            raise InvalidRequest(f"golden line {lineno}: expected a JSON object")
        question = payload.get("question")
        if not isinstance(question, str) or not question.strip():
            raise InvalidRequest(f"golden line {lineno}: question must be a non-empty string")
        rows.append(FixtureInput(name=f"q-{lineno:03d}", payload=payload))
    return _select(rows, subset)
