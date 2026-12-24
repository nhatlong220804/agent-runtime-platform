"""Contracts for diff jobs and per-fixture diff rows (M5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

DIFF_QUEUE_NAME = "diffs"
DIFF_STATUSES = ("queued", "running", "succeeded", "failed")
DIFF_ITEM_FLAGS = (
    "outcome_changed",
    "new_failure",
    "fixed_failure",
    "latency_regression",
    "cost_delta",
)

DEFAULT_CONCURRENCY = 4
MAX_CONCURRENCY = 32
DEFAULT_WAIT_TIMEOUT_SECONDS = 600
MAX_WAIT_TIMEOUT_SECONDS = 7200
MAX_TIMEOUT_SECONDS = 3600
MAX_ATTEMPTS = 10


@dataclass(frozen=True)
class DiffJob:
    id: str
    base_version_id: str
    candidate_version_id: str
    fixture_set_id: str
    status: str
    settings: dict[str, Any]
    summary: dict[str, Any] | None
    provenance: dict[str, Any] | None
    error_code: str | None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(frozen=True)
class DiffItem:
    id: str
    diff_id: str
    fixture_id: str
    base_run_id: str | None = None
    candidate_run_id: str | None = None
    outcome_base: str | None = None
    outcome_candidate: str | None = None
    latency_base_ms: int | None = None
    latency_candidate_ms: int | None = None
    cost_base: Decimal | None = None
    cost_candidate: Decimal | None = None
    tokens_base: dict[str, Any] | None = None
    tokens_candidate: dict[str, Any] | None = None
    flags: list[str] = field(default_factory=list)
    explanation_codes: list[str] = field(default_factory=list)
    excluded_side: str | None = None
    exclusion_reason: str | None = None


@dataclass(frozen=True)
class DiffExclusion:
    fixture_id: str
    side: str
    reason: str


@dataclass(frozen=True)
class DiffFlaggedItem:
    fixture_id: str
    flags: list[str]
    explanation_codes: list[str]
