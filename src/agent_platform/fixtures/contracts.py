"""Contracts for fixture sets and canonical fixture hashing (M5)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..domain.fingerprint import canonical_json


@dataclass(frozen=True)
class FixtureInput:
    name: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class Fixture:
    id: str
    set_id: str
    name: str
    payload: dict[str, Any]
    payload_hash: str


@dataclass(frozen=True)
class FixtureSet:
    id: str
    name: str
    source: str
    item_count: int
    hash: str
    created_at: datetime


def fixture_payload_hash(payload: dict[str, Any]) -> str:
    """SHA-256 over a fixture payload's canonical JSON."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def fixture_set_hash(items: Sequence[FixtureInput]) -> str:
    """Content hash of a fixture set: canonical items sorted by fixture name.

    The hash covers only fixture names and payloads, never the set name, source, row ids or
    creation time, so reordering input items keeps the hash and any item change alters it.
    """
    ordered = sorted(items, key=lambda item: item.name)
    canonical = [{"name": item.name, "payload": item.payload} for item in ordered]
    return hashlib.sha256(canonical_json(canonical).encode("utf-8")).hexdigest()
