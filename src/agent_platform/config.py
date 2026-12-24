"""Environment-backed settings.

Names mirror the defaults in docs/CONSTRAINTS.md. Keep parsing simple: no new settings
dependency is needed for a handful of values.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

DEFAULT_DATABASE_URL = "postgresql+psycopg://agent:agent@localhost:5432/agent_platform"
DEFAULT_REDIS_URL = "redis://localhost:6379/0"


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return default if raw is None or raw == "" else int(raw)


def _float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    return default if raw is None or raw == "" else float(raw)


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean (got {raw!r})")


def _decimal(name: str, default: Decimal) -> Decimal:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = Decimal(raw.strip())
    except InvalidOperation as exc:
        raise ValueError(f"{name} must be a decimal (got {raw!r})") from exc
    if not value.is_finite() or value < 0:
        raise ValueError(f"{name} must be a finite non-negative decimal (got {raw!r})")
    return value


def _webhook_secrets() -> dict[str, str]:
    raw = os.environ.get("WEBHOOK_SECRETS")
    if raw is None or raw.strip() == "":
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(
            "WEBHOOK_SECRETS must be a JSON object mapping source to secret"
        ) from exc
    if not isinstance(parsed, dict):
        raise ValueError("WEBHOOK_SECRETS must be a JSON object mapping source to secret")
    for source, secret in parsed.items():
        if (
            not isinstance(source, str)
            or not source
            or not isinstance(secret, str)
            or not secret
        ):
            raise ValueError("WEBHOOK_SECRETS keys and values must be non-empty strings")
    return dict(parsed)


@dataclass(frozen=True)
class Settings:
    database_url: str = DEFAULT_DATABASE_URL
    redis_url: str = DEFAULT_REDIS_URL

    api_default_page_size: int = 20
    api_max_page_size: int = 100

    run_default_timeout_seconds: int = 30
    run_default_max_attempts: int = 3
    run_retry_base_seconds: float = 1.0
    run_retry_cap_seconds: float = 60.0
    run_stale_after_seconds: int = 60
    run_input_max_bytes: int = 16_384

    worker_id: str = "worker-local"
    runner: str = "echo"
    store_dir: str = "store"
    rag_project_path: str = ""
    rq_simple_worker: bool = False

    scheduler_enabled: bool = False
    scheduler_tick_seconds: float = 1.0
    webhook_secrets: dict[str, str] = field(default_factory=dict)
    sse_poll_ms: int = 300
    sse_heartbeat_seconds: float = 15.0
    heartbeat_seconds: float = 5.0
    lease_ttl_seconds: float = 30.0
    approval_ttl_seconds: int = 86_400
    tool_max_calls_per_run: int = 20
    model_tokens_in_limit: int = 8_000
    model_tokens_out_limit: int = 4_000
    model_cost_limit_usd: Decimal = Decimal("0")
    model_pricing_json: str = ""
    reaper_enabled: bool = False
    reaper_tick_seconds: float = 1.0
    reaper_grace_seconds: float = 10.0
    reconcile_enabled: bool = False
    reconcile_tick_seconds: float = 5.0
    reconcile_age_seconds: float = 30.0
    model_provider_url: str = ""
    model_provider_api_key: str = ""
    model_provider_timeout_seconds: float = 30.0
    agent_model: str = "gpt-6.2-sol"
    agent_max_output_tokens: int = 1024
    otel_enabled: bool = False
    log_json: bool = False
    diff_worker_enabled: bool = False
    diff_poll_interval_seconds: float = 0.25
    diff_default_wait_timeout_seconds: int = 600

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            database_url=os.environ.get("DATABASE_URL") or DEFAULT_DATABASE_URL,
            redis_url=os.environ.get("REDIS_URL") or DEFAULT_REDIS_URL,
            api_default_page_size=_int("API_DEFAULT_PAGE_SIZE", 20),
            api_max_page_size=_int("API_MAX_PAGE_SIZE", 100),
            run_default_timeout_seconds=_int("RUN_DEFAULT_TIMEOUT_SECONDS", 30),
            run_default_max_attempts=_int("RUN_DEFAULT_MAX_ATTEMPTS", 3),
            run_retry_base_seconds=_float("RUN_RETRY_BASE_SECONDS", 1.0),
            run_retry_cap_seconds=_float("RUN_RETRY_CAP_SECONDS", 60.0),
            run_stale_after_seconds=_int("RUN_STALE_AFTER_SECONDS", 60),
            run_input_max_bytes=_int("RUN_INPUT_MAX_BYTES", 16_384),
            worker_id=os.environ.get("WORKER_ID") or "worker-local",
            runner=os.environ.get("RUNNER") or "echo",
            store_dir=os.environ.get("STORE_DIR") or "store",
            rag_project_path=os.environ.get("RAG_PROJECT_PATH") or "",
            rq_simple_worker=_bool("RQ_SIMPLE_WORKER", False),
            scheduler_enabled=_bool("SCHEDULER_ENABLED", False),
            scheduler_tick_seconds=_float("SCHEDULER_TICK_SECONDS", 1.0),
            webhook_secrets=_webhook_secrets(),
            sse_poll_ms=_int("SSE_POLL_MS", 300),
            sse_heartbeat_seconds=_float("SSE_HEARTBEAT_SECONDS", 15.0),
            heartbeat_seconds=_float("HEARTBEAT_SECONDS", 5.0),
            lease_ttl_seconds=_float("LEASE_TTL_SECONDS", 30.0),
            approval_ttl_seconds=_int("APPROVAL_TTL_SECONDS", 86_400),
            tool_max_calls_per_run=_int("TOOL_MAX_CALLS_PER_RUN", 20),
            model_tokens_in_limit=_int("MODEL_TOKENS_IN_LIMIT", 8_000),
            model_tokens_out_limit=_int("MODEL_TOKENS_OUT_LIMIT", 4_000),
            model_cost_limit_usd=_decimal("MODEL_COST_LIMIT_USD", Decimal("0")),
            model_pricing_json=os.environ.get("MODEL_PRICING_JSON") or "",
            model_provider_url=os.environ.get("MODEL_PROVIDER_URL") or "",
            model_provider_api_key=os.environ.get("MODEL_PROVIDER_API_KEY") or "",
            model_provider_timeout_seconds=_float("MODEL_PROVIDER_TIMEOUT_SECONDS", 30.0),
            agent_model=os.environ.get("AGENT_MODEL") or "gpt-6.2-sol",
            agent_max_output_tokens=_int("AGENT_MAX_OUTPUT_TOKENS", 1024),
            reaper_enabled=_bool("REAPER_ENABLED", False),
            reaper_tick_seconds=_float("REAPER_TICK_SECONDS", 1.0),
            reaper_grace_seconds=_float("REAPER_GRACE_SECONDS", 10.0),
            reconcile_enabled=_bool("RECONCILE_ENABLED", False),
            reconcile_tick_seconds=_float("RECONCILE_TICK_SECONDS", 5.0),
            reconcile_age_seconds=_float("RECONCILE_AGE_SECONDS", 30.0),
            otel_enabled=_bool("OTEL_ENABLED", False),
            log_json=_bool("LOG_JSON", False),
            diff_worker_enabled=_bool("DIFF_WORKER_ENABLED", False),
            diff_poll_interval_seconds=_float("DIFF_POLL_INTERVAL_SECONDS", 0.25),
            diff_default_wait_timeout_seconds=_int(
                "DIFF_DEFAULT_WAIT_TIMEOUT_SECONDS", 600
            ),
        )
