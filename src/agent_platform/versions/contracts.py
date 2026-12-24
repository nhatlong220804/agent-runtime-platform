"""Contracts for the immutable agent/version registry (M5)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..domain.fingerprint import canonical_json

PROMPT_REF_PREFIX = "sha256:"


@dataclass(frozen=True)
class Agent:
    id: str
    name: str
    created_at: datetime


@dataclass(frozen=True)
class AgentVersion:
    id: str
    agent_id: str
    agent_name: str
    version: str
    model: str
    prompt_ref: str
    tools: list[dict[str, str]]
    settings: dict[str, Any]
    config_hash: str
    created_at: datetime


def prompt_ref_for_text(prompt_text: str) -> str:
    """Content-addressed prompt reference: SHA-256 over the UTF-8 prompt text.

    Prompt text itself is not stored on the version row; only this reference is.
    """
    if not isinstance(prompt_text, str):
        raise TypeError("prompt text must be a string")
    return PROMPT_REF_PREFIX + hashlib.sha256(prompt_text.encode("utf-8")).hexdigest()


def version_config_hash(
    *,
    version: str,
    model: str,
    prompt_ref: str,
    tools: list[dict[str, str]],
    settings: dict[str, Any],
) -> str:
    """SHA-256 over the canonical config payload (design 005 5.3)."""
    payload = {
        "version": version,
        "model": model,
        "prompt_ref": prompt_ref,
        "tools": tools,
        "settings": settings,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
