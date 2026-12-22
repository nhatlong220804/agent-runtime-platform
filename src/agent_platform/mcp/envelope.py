"""M4-T06 tool result envelope validation, redaction, truncation and safe summary.

Raw tool output is untrusted data. This module redacts secrets/PII recursively, enforces the
design caps (256 KiB raw serialized cap, 32 KiB model-facing envelope data cap), validates the
typed envelope shape, and provides a compact summary (never the raw payload) for persistence.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..observability.logs import REDACTED, SENSITIVE_KEYS, redact_text

MODEL_RESULT_CAP_BYTES = 32 * 1024
RAW_RESULT_CAP_BYTES = 256 * 1024
ENVELOPE_KEYS = frozenset(
    {
        "status",
        "tool",
        "data",
        "error_code",
        "output_count",
        "output_bytes",
        "latency_ms",
        "truncated",
    }
)


class ResultEnvelopeError(ValueError):
    """Raised when a tool result cannot form a valid bounded envelope."""


@dataclass(frozen=True)
class EnvelopeBuild:
    envelope: dict[str, Any]
    truncated: bool
    original_bytes: int
    raw_cap_exceeded: bool


def _canonical_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ResultEnvelopeError(f"result is not JSON serializable: {exc}") from exc


def _redact(value: Any, seen: set[int]) -> Any:
    if isinstance(value, Mapping):
        marker = id(value)
        if marker in seen:
            raise ResultEnvelopeError("cyclic result data")
        seen.add(marker)
        try:
            redacted: dict[str, Any] = {}
            for key, item in value.items():
                key_text = str(key)
                if key_text.lower() in SENSITIVE_KEYS:
                    redacted[key_text] = REDACTED
                else:
                    redacted[key_text] = _redact(item, seen)
            return redacted
        finally:
            seen.remove(marker)
    if isinstance(value, (list, tuple)):
        marker = id(value)
        if marker in seen:
            raise ResultEnvelopeError("cyclic result data")
        seen.add(marker)
        try:
            return [_redact(item, seen) for item in value]
        finally:
            seen.remove(marker)
    if isinstance(value, str):
        return redact_text(value)
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise ResultEnvelopeError("non-finite float in result data")
        return value
    raise ResultEnvelopeError(
        f"unsupported result value type: {type(value).__name__}"
    )


def redact_result_data(value: Any) -> Any:
    """Recursively redact sensitive keys/patterns from untrusted tool result data."""
    return _redact(value, set())


def _output_count(data: Any) -> int:
    if data is None:
        return 0
    if isinstance(data, list):
        return len(data)
    if isinstance(data, Mapping) and isinstance(data.get("items"), list):
        return len(data["items"])
    return 1


def _preview_within_cap(
    source: bytes, original_bytes: int, cap: int
) -> dict[str, Any]:
    text = source.decode("utf-8", errors="ignore")

    def wrap(prefix: str) -> dict[str, Any]:
        return {
            "truncated": True,
            "original_bytes": original_bytes,
            "preview": prefix,
        }

    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if len(_canonical_bytes(wrap(text[:middle]))) <= cap:
            low = middle
        else:
            high = middle - 1
    result = wrap(text[:low])
    if len(_canonical_bytes(result)) > cap:
        raise ResultEnvelopeError("cannot fit truncated result preview within cap")
    return result


def validate_result_envelope(envelope: Any) -> None:
    if not isinstance(envelope, Mapping):
        raise ResultEnvelopeError("result envelope must be an object")
    if set(envelope) != ENVELOPE_KEYS:
        raise ResultEnvelopeError("result envelope fields do not match contract")
    if envelope.get("status") not in {"ok", "error"}:
        raise ResultEnvelopeError("result envelope status must be ok or error")
    tool = envelope.get("tool")
    if not isinstance(tool, Mapping) or set(tool) != {"name", "version"}:
        raise ResultEnvelopeError("result envelope tool must be {name, version}")
    if not isinstance(tool.get("name"), str) or not tool["name"]:
        raise ResultEnvelopeError("result envelope tool.name must be non-empty")
    if not isinstance(tool.get("version"), str) or not tool["version"]:
        raise ResultEnvelopeError("result envelope tool.version must be non-empty")
    data_bytes = _canonical_bytes(envelope.get("data"))
    if len(data_bytes) > MODEL_RESULT_CAP_BYTES:
        raise ResultEnvelopeError("result envelope data exceeds model cap")
    output_bytes = envelope.get("output_bytes")
    if (
        not isinstance(output_bytes, int)
        or isinstance(output_bytes, bool)
        or output_bytes < 0
        or output_bytes != len(data_bytes)
    ):
        raise ResultEnvelopeError("result envelope output_bytes mismatch")
    output_count = envelope.get("output_count")
    if (
        not isinstance(output_count, int)
        or isinstance(output_count, bool)
        or output_count < 0
    ):
        raise ResultEnvelopeError("result envelope output_count must be a non-negative int")
    latency_ms = envelope.get("latency_ms")
    if (
        not isinstance(latency_ms, int)
        or isinstance(latency_ms, bool)
        or latency_ms < 0
    ):
        raise ResultEnvelopeError("result envelope latency_ms must be a non-negative int")
    if not isinstance(envelope.get("truncated"), bool):
        raise ResultEnvelopeError("result envelope truncated must be a bool")
    error_code = envelope.get("error_code")
    if envelope["status"] == "ok":
        if error_code is not None:
            raise ResultEnvelopeError("ok envelope must not carry error_code")
    elif not isinstance(error_code, str) or not error_code:
        raise ResultEnvelopeError("error envelope must carry error_code")


def build_result_envelope(
    *,
    tool_name: str,
    tool_version: str,
    data: Any,
    error_code: str | None,
    latency_ms: int,
    is_error: bool,
) -> EnvelopeBuild:
    redacted = redact_result_data(data)
    original_bytes = len(_canonical_bytes(redacted))
    raw_cap_exceeded = original_bytes > RAW_RESULT_CAP_BYTES
    source = (
        _canonical_bytes(redacted)[:RAW_RESULT_CAP_BYTES]
        if raw_cap_exceeded
        else _canonical_bytes(redacted)
    )
    if len(source) <= MODEL_RESULT_CAP_BYTES:
        output_data = redacted
        truncated = raw_cap_exceeded
    else:
        truncated = True
        output_data = _preview_within_cap(
            source, original_bytes, MODEL_RESULT_CAP_BYTES
        )
    output_bytes = len(_canonical_bytes(output_data))
    resolved_error = (
        error_code if (is_error and error_code) else ("tool_error" if is_error else None)
    )
    envelope: dict[str, Any] = {
        "status": "error" if is_error else "ok",
        "tool": {"name": tool_name, "version": tool_version},
        "data": output_data,
        "error_code": resolved_error,
        "output_count": _output_count(redacted),
        "output_bytes": output_bytes,
        "latency_ms": max(0, int(latency_ms)),
        "truncated": truncated,
    }
    validate_result_envelope(envelope)
    return EnvelopeBuild(
        envelope=envelope,
        truncated=truncated,
        original_bytes=original_bytes,
        raw_cap_exceeded=raw_cap_exceeded,
    )
