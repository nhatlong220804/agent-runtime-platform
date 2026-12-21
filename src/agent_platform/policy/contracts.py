"""M4 policy rule contracts (Pydantic/API-facing rule dataclass; engine lives in engine.py)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class PolicyRule:
    id: str
    rule_version: int
    tool_name: str
    tool_version: str | None
    effect: str
    conditions: dict[str, Any]
    priority: int
    enabled: bool
    created_at: datetime
    created_by: str
