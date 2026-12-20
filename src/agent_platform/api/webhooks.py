"""Signed webhook trigger (M3-T04).

`POST /webhooks/{source}` verifies `X-Signature: sha256=<hex(HMAC_SHA256(secret,
timestamp + "." + raw_body))>` with a 300 s `X-Timestamp` skew window and constant-time compare,
then creates one run through the shared run contract with `trigger_type="webhook"`. The
deterministic trigger key is `X-Delivery-Id` when supplied, otherwise
`sha256("webhook|" + source + "|" + raw_body)`; identical deliveries replay 200, a conflicting
body/delivery returns 409. Unknown sources return 404 before any signature work. Source secrets
come from the `WEBHOOK_SECRETS` JSON object (source -> secret).
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any

from fastapi import APIRouter, Header, Request, Response
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ..config import Settings
from ..domain.clock import Clock
from ..domain.errors import (
    InvalidRequest,
    QueueUnavailable,
    WebhookSignatureInvalid,
    WebhookSourceNotFound,
    WebhookTimestampSkew,
)
from ..domain.models import TRIGGER_KEY_MAX
from ..observability.tracing import Tracing
from ..service.queue import Queue
from ..service.runs import CreateRunResult, RunService
from .schemas import RunCreateRequest, RunOut, to_run_out

WEBHOOK_TIMESTAMP_SKEW_SECONDS = 300


def sign_webhook(secret: str, timestamp: str, raw_body: bytes) -> str:
    """Return the `X-Signature` header value for a timestamp and raw request body."""
    message = timestamp.encode("utf-8") + b"." + raw_body
    digest = hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    *,
    secret: str,
    timestamp: str | None,
    signature: str | None,
    raw_body: bytes,
    now_epoch: int,
    max_skew_seconds: int = WEBHOOK_TIMESTAMP_SKEW_SECONDS,
) -> None:
    if timestamp is None or timestamp == "":
        raise WebhookTimestampSkew("missing X-Timestamp header")
    try:
        parsed_timestamp = int(timestamp)
    except (TypeError, ValueError) as exc:
        raise WebhookTimestampSkew("invalid X-Timestamp header") from exc
    if abs(now_epoch - parsed_timestamp) > max_skew_seconds:
        raise WebhookTimestampSkew(
            f"timestamp skew exceeds {max_skew_seconds} seconds"
        )
    if signature is None or not signature.startswith("sha256="):
        raise WebhookSignatureInvalid("missing or malformed X-Signature header")
    expected = sign_webhook(secret, timestamp, raw_body).removeprefix("sha256=")
    supplied = signature.removeprefix("sha256=")
    if not hmac.compare_digest(expected, supplied):
        raise WebhookSignatureInvalid("signature mismatch")


def webhook_trigger_key(
    source: str, raw_body: bytes, delivery_id: str | None = None
) -> str:
    if delivery_id is not None:
        if not isinstance(delivery_id, str) or not (1 <= len(delivery_id) <= TRIGGER_KEY_MAX):
            raise InvalidRequest(
                f"X-Delivery-Id must be a string of 1..{TRIGGER_KEY_MAX} characters"
            )
        return delivery_id
    material = b"webhook|" + source.encode("utf-8") + b"|" + raw_body
    return hashlib.sha256(material).hexdigest()


def _run_idempotency_key(trigger_key: str) -> str:
    if 8 <= len(trigger_key) <= 128:
        return trigger_key
    return hashlib.sha256(
        b"webhook|idempotency|" + trigger_key.encode("utf-8")
    ).hexdigest()


def parse_webhook_payload(raw_body: bytes) -> RunCreateRequest:
    try:
        data: Any = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidRequest("webhook body must be valid UTF-8 JSON") from exc
    if not isinstance(data, dict):
        raise InvalidRequest("webhook body must be a JSON object")
    try:
        return RunCreateRequest.model_validate(data)
    except ValidationError as exc:
        raise InvalidRequest("invalid webhook run payload") from exc


def _process_webhook(
    *,
    source: str,
    raw_body: bytes,
    signature: str | None,
    timestamp: str | None,
    delivery_id: str | None,
    service: RunService,
    queue: Queue,
    clock: Clock,
    settings: Settings,
    tracing: Tracing,
) -> CreateRunResult:
    secret = settings.webhook_secrets.get(source)
    if secret is None:
        raise WebhookSourceNotFound(f"unknown webhook source: {source}")
    verify_webhook_signature(
        secret=secret,
        timestamp=timestamp,
        signature=signature,
        raw_body=raw_body,
        now_epoch=int(clock.now().timestamp()),
    )
    payload = parse_webhook_payload(raw_body)
    trigger_key = webhook_trigger_key(source, raw_body, delivery_id)
    with tracing.span(
        "run.create",
        attributes={
            "agent_name": payload.agent_name,
            "agent_version": payload.agent_version,
            "trigger_type": "webhook",
        },
    ) as span:
        result = service.create_run(
            agent_name=payload.agent_name,
            agent_version=payload.agent_version,
            input=payload.input.model_dump(),
            idempotency_key=_run_idempotency_key(trigger_key),
            timeout_seconds=payload.timeout_seconds,
            max_attempts=payload.max_attempts,
            trigger_type="webhook",
            trigger_key=trigger_key,
            trace_id=tracing.current_trace_id(),
        )
        span.set_attribute("run_id", result.run.id)
        if result.created:
            with tracing.span("queue.enqueue", attributes={"run_id": result.run.id}):
                try:
                    queue.enqueue(result.run.id)
                except QueueUnavailable as exc:
                    raise QueueUnavailable(
                        f"run stored as queued but queue dispatch failed: {exc}"
                    ) from exc
    return result


def build_webhook_router(
    *,
    service: RunService,
    queue: Queue,
    clock: Clock,
    settings: Settings,
    tracing: Tracing,
) -> APIRouter:
    router = APIRouter()

    @router.post("/webhooks/{source}", response_model=RunOut)
    async def receive_webhook(
        source: str,
        request: Request,
        response: Response,
        x_signature: str | None = Header(default=None, alias="X-Signature"),
        x_timestamp: str | None = Header(default=None, alias="X-Timestamp"),
        x_delivery_id: str | None = Header(default=None, alias="X-Delivery-Id"),
    ) -> RunOut:
        raw_body = await request.body()
        result = await run_in_threadpool(
            lambda: _process_webhook(
                source=source,
                raw_body=raw_body,
                signature=x_signature,
                timestamp=x_timestamp,
                delivery_id=x_delivery_id,
                service=service,
                queue=queue,
                clock=clock,
                settings=settings,
                tracing=tracing,
            )
        )
        response.status_code = 201 if result.created else 200
        return to_run_out(result.run)

    return router
