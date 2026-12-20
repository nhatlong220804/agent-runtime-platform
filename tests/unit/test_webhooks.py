from __future__ import annotations

import hashlib
import hmac

import pytest

from agent_platform.api.webhooks import (
    WEBHOOK_TIMESTAMP_SKEW_SECONDS,
    sign_webhook,
    verify_webhook_signature,
    webhook_trigger_key,
)
from agent_platform.domain.errors import (
    InvalidRequest,
    WebhookSignatureInvalid,
    WebhookTimestampSkew,
)

SECRET = "test-webhook-secret"
NOW = 1_767_225_600  # 2026-01-01T00:00:00Z
RAW = b'{"agent_name":"echo","agent_version":"0.1.0","input":{"message":"hi"}}'


def test_webhook_trigger_key_prefers_delivery_id_and_hashes_source_plus_raw_body():
    assert webhook_trigger_key("github", RAW, "delivery-0001") == "delivery-0001"
    expected = hashlib.sha256(b"webhook|github|" + RAW).hexdigest()
    assert webhook_trigger_key("github", RAW) == expected
    assert webhook_trigger_key("stripe", RAW) != expected
    assert webhook_trigger_key("github", RAW + b" ") != expected
    assert webhook_trigger_key("github", RAW, " delivery-0001 ") == " delivery-0001 "


@pytest.mark.parametrize("delivery_id", ["", "x" * 129])
def test_webhook_trigger_key_rejects_invalid_delivery_id(delivery_id):
    with pytest.raises(InvalidRequest):
        webhook_trigger_key("github", RAW, delivery_id)


def test_sign_and_verify_webhook_signature_accepts_valid_request():
    timestamp = str(NOW)
    signature = sign_webhook(SECRET, timestamp, RAW)
    assert signature.startswith("sha256=") and len(signature) == len("sha256=") + 64
    verify_webhook_signature(
        secret=SECRET,
        timestamp=timestamp,
        signature=signature,
        raw_body=RAW,
        now_epoch=NOW,
    )


def test_verify_rejects_bad_or_missing_signature():
    timestamp = str(NOW)
    signature = sign_webhook(SECRET, timestamp, RAW)
    bad_cases = [
        (SECRET + "x", timestamp, signature, RAW),
        (SECRET, timestamp, sign_webhook(SECRET, timestamp, RAW + b"tampered"), RAW),
        (SECRET, timestamp, "sha256=" + "0" * 64, RAW),
        (SECRET, timestamp, signature.removeprefix("sha256="), RAW),
        (SECRET, timestamp, None, RAW),
        (SECRET, timestamp, "", RAW),
    ]
    for secret, ts, sig, body in bad_cases:
        with pytest.raises(WebhookSignatureInvalid) as exc:
            verify_webhook_signature(
                secret=secret,
                timestamp=ts,
                signature=sig,
                raw_body=body,
                now_epoch=NOW,
            )
        assert exc.value.http_status == 401


def test_verify_enforces_timestamp_skew_window_of_300_seconds():
    assert WEBHOOK_TIMESTAMP_SKEW_SECONDS == 300
    for offset in (-300, 0, 300):
        ts = str(NOW + offset)
        verify_webhook_signature(
            secret=SECRET,
            timestamp=ts,
            signature=sign_webhook(SECRET, ts, RAW),
            raw_body=RAW,
            now_epoch=NOW,
        )
    for offset in (-301, 301):
        ts = str(NOW + offset)
        with pytest.raises(WebhookTimestampSkew) as exc:
            verify_webhook_signature(
                secret=SECRET,
                timestamp=ts,
                signature=sign_webhook(SECRET, ts, RAW),
                raw_body=RAW,
                now_epoch=NOW,
            )
        assert exc.value.http_status == 401


@pytest.mark.parametrize("timestamp", [None, "", "not-a-number", "1.5"])
def test_verify_rejects_missing_or_invalid_timestamp(timestamp):
    with pytest.raises(WebhookTimestampSkew):
        verify_webhook_signature(
            secret=SECRET,
            timestamp=timestamp,
            signature=sign_webhook(SECRET, str(NOW), RAW),
            raw_body=RAW,
            now_epoch=NOW,
        )


def test_verify_uses_constant_time_compare(monkeypatch):
    calls: list[tuple[str, str]] = []
    real = hmac.compare_digest

    def spy(left, right):
        calls.append((left, right))
        return real(left, right)

    monkeypatch.setattr("agent_platform.api.webhooks.hmac.compare_digest", spy)
    timestamp = str(NOW)
    verify_webhook_signature(
        secret=SECRET,
        timestamp=timestamp,
        signature=sign_webhook(SECRET, timestamp, RAW),
        raw_body=RAW,
        now_epoch=NOW,
    )
    assert len(calls) == 1
