"""Canonical JSON and the create-request fingerprint used for idempotency."""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(value: Any) -> str:
    """Deterministic JSON: sorted keys, no extra whitespace, UTF-8 preserved."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def request_fingerprint(
    *,
    agent_name: str,
    agent_version: str,
    input: dict[str, Any],
    timeout_seconds: int,
    max_attempts: int,
) -> str:
    """SHA-256 over the canonical semantic create request.

    The idempotency key alone does not identify a body; this fingerprint does.
    """
    payload = {
        "agent_name": agent_name,
        "agent_version": agent_version,
        "input": input,
        "timeout_seconds": timeout_seconds,
        "max_attempts": max_attempts,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def input_size_bytes(input: dict[str, Any]) -> int:
    return len(canonical_json(input).encode("utf-8"))
