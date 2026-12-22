"""Structured JSON logging with secret/PII redaction (M3-T12, ADR 007).

Every line is a JSON object with `ts`, `level`, `component`, `event`, `run_id`, `attempt`, `msg`
and `error_code` (plus bounded sanitized extras). Sensitive keys (`password`, `secret`, `token`,
`authorization`, `raw_body`, ... ) are replaced with `[REDACTED]`, bearer credentials and
key=value secrets are redacted, and e-mail addresses are replaced with `[REDACTED_EMAIL]`.
"""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

REDACTED = "[REDACTED]"
REDACTED_EMAIL = "[REDACTED_EMAIL]"

_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "passwd",
        "secret",
        "token",
        "access_token",
        "refresh_token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "set-cookie",
        "x-signature",
        "signature",
        "webhook_secret",
        "private_key",
        "raw_body",
        "body",
        "request_body",
        "payload",
        "input",
        "email",
    }
)
SENSITIVE_KEYS = _SENSITIVE_KEYS
_RESERVED = set(vars(logging.LogRecord("x", 0, __file__, 0, "", (), None))) | {
    "message",
    "asctime",
}
_RESERVED |= {"event", "component", "run_id", "attempt", "error_code"}

_BEARER_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
_KEYVAL_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|access_token|refresh_token|api[_-]?key|"
    r"authorization|cookie|x-signature|signature|webhook_secret|private_key)\b"
    r"(\s*[=:]\s*)([^\s,;\"']+)"
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def redact_text(text: str) -> str:
    if not isinstance(text, str):
        text = str(text)
    lowered = text.lower()
    redacted = text
    if "bearer" in lowered or "basic" in lowered:
        redacted = _BEARER_RE.sub(lambda m: f"{m.group(1)} {REDACTED}", redacted)
    if "=" in redacted or ":" in redacted:
        redacted = _KEYVAL_RE.sub(
            lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", redacted
        )
    if "@" in redacted:
        redacted = _EMAIL_RE.sub(REDACTED_EMAIL, redacted)
    return redacted


def _sanitize_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return sanitize_fields(value)
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)[:2000]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redact_text(str(value))[:1000]


def sanitize_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    sanitized: dict[str, Any] = {}
    for key, value in fields.items():
        key_text = str(key)
        if key_text.lower() in _SENSITIVE_KEYS:
            sanitized[key_text] = REDACTED
        else:
            sanitized[key_text] = _sanitize_value(value)
    return sanitized


class JsonFormatter(logging.Formatter):
    def __init__(self, default_component: str = "app") -> None:
        super().__init__()
        self.default_component = default_component

    def _component(self, record: logging.LogRecord) -> str:
        explicit = getattr(record, "component", None)
        if isinstance(explicit, str) and explicit:
            return explicit
        name = record.name
        if name.startswith("agent_platform."):
            return name.removeprefix("agent_platform.")
        if name.startswith("uvicorn"):
            return "api"
        if name in {"agent_platform", "root"}:
            return self.default_component
        return name.split(".")[0]

    def format(self, record: logging.LogRecord) -> str:
        run_id = getattr(record, "run_id", None)
        attempt = getattr(record, "attempt", None)
        error_code = getattr(record, "error_code", None)
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC)
            .isoformat()
            .replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "component": self._component(record),
            "event": str(getattr(record, "event", None) or "log")[:64],
            "run_id": str(run_id) if run_id is not None else None,
            "attempt": (
                attempt
                if isinstance(attempt, int) and not isinstance(attempt, bool)
                else None
            ),
            "msg": redact_text(record.getMessage())[:4000],
            "error_code": str(error_code)[:64] if error_code is not None else None,
        }
        extras = {
            key: value
            for key, value in record.__dict__.items()
            if key not in _RESERVED and not key.startswith("_")
        }
        if extras:
            payload.update(sanitize_fields(extras))
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))[
                :4000
            ]
        return json.dumps(payload, ensure_ascii=False, default=str)


def build_json_handler(
    stream: Any = None,
    *,
    component: str = "app",
) -> logging.StreamHandler:
    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(JsonFormatter(default_component=component))
    return handler


def configure_json_logging(
    *,
    component: str = "app",
    level: int | str = logging.INFO,
    stream: Any = None,
) -> None:
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    root.addHandler(build_json_handler(stream, component=component))
