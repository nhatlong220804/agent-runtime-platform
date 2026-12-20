from __future__ import annotations

import io
import json
import logging
from datetime import datetime

from agent_platform.observability.logs import (
    REDACTED,
    build_json_handler,
    configure_json_logging,
    redact_text,
    sanitize_fields,
)

REQUIRED_FIELDS = {
    "ts",
    "level",
    "component",
    "event",
    "run_id",
    "attempt",
    "msg",
    "error_code",
}


def parse_ts(value: str) -> None:
    assert value.endswith("Z")
    datetime.fromisoformat(value.removesuffix("Z") + "+00:00")


def test_json_formatter_emits_required_fields_and_redacts_secrets_and_pii():
    stream = io.StringIO()
    handler = build_json_handler(stream, component="worker")
    logger = logging.getLogger("agent_platform.worker.logtest")
    logger.handlers = [handler]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)

    logger.warning(
        "stale_worker_rejected attempt=1 password=hunter2 email=alice@example.com "
        "token=tok_abc123",
        extra={
            "event": "stale_worker_rejected",
            "run_id": "run-123",
            "attempt": 1,
            "error_code": "runner_permanent",
            "worker_id": "w-1",
            "authorization": "Bearer super.secret",
            "raw_body": '{"password":"x"}',
            "note": "contact bob@example.com with password=pw2",
        },
    )
    lines = stream.getvalue().splitlines()
    assert len(lines) == 1
    payload = json.loads(lines[0])
    assert REQUIRED_FIELDS <= set(payload)
    parse_ts(payload["ts"])
    assert payload["level"] == "warning"
    assert payload["component"] == "worker.logtest"
    assert payload["event"] == "stale_worker_rejected"
    assert payload["run_id"] == "run-123"
    assert payload["attempt"] == 1
    assert payload["error_code"] == "runner_permanent"
    assert payload["worker_id"] == "w-1"
    assert payload["authorization"] == REDACTED
    assert payload["raw_body"] == REDACTED
    assert "hunter2" not in lines[0]
    assert "tok_abc123" not in lines[0]
    assert "super.secret" not in lines[0]
    assert "alice@example.com" not in lines[0]
    assert "bob@example.com" not in lines[0]
    assert "pw2" not in lines[0]
    assert "[REDACTED_EMAIL]" in payload["msg"]
    assert REDACTED in payload["msg"]


def test_redact_text_and_sanitize_fields_cover_nested_values():
    text = redact_text(
        "Authorization: Bearer abc.def.ghi password=secret1 token=t2 "
        "api_key=k3 email=user@example.com"
    )
    assert "abc.def.ghi" not in text
    assert "secret1" not in text and "t2" not in text and "k3" not in text
    assert "user@example.com" not in text
    assert "[REDACTED_EMAIL]" in text

    sanitized = sanitize_fields(
        {
            "headers": {"Authorization": "Bearer x", "X-Signature": "sha256=abc"},
            "email": "a@b.com",
            "nested": [{"password": "p", "safe": "ok"}],
            "secret": "s3cr3t",
            "run_id": "run-1",
        }
    )
    assert sanitized["headers"]["Authorization"] == REDACTED
    assert sanitized["headers"]["X-Signature"] == REDACTED
    assert sanitized["email"] == REDACTED
    assert sanitized["nested"][0]["password"] == REDACTED
    assert sanitized["nested"][0]["safe"] == "ok"
    assert sanitized["secret"] == REDACTED
    assert sanitized["run_id"] == "run-1"


def test_configure_json_logging_writes_json_lines_to_stream():
    root = logging.getLogger()
    old_handlers = list(root.handlers)
    old_level = root.level
    stream = io.StringIO()
    logger = logging.getLogger("agent_platform.api.testcfg")
    old_logger_handlers = list(logger.handlers)
    old_propagate = logger.propagate
    old_logger_level = logger.level
    try:
        configure_json_logging(component="api", level=logging.INFO, stream=stream)
        logger.setLevel(logging.INFO)
        logger.propagate = True
        logger.info("scheduled tick", extra={"event": "tick", "run_id": "run-9"})
        lines = stream.getvalue().splitlines()
        assert len(lines) == 1
        payload = json.loads(lines[0])
        assert payload["event"] == "tick"
        assert payload["run_id"] == "run-9"
        assert payload["component"] == "api.testcfg"
        assert payload["level"] == "info"
        assert REQUIRED_FIELDS <= set(payload)
        parse_ts(payload["ts"])
    finally:
        logger.handlers = old_logger_handlers
        logger.propagate = old_propagate
        logger.setLevel(old_logger_level)
        root.handlers = old_handlers
        root.setLevel(old_level)
