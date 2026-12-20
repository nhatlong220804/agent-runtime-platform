"""Environment-backed settings.

Names mirror the defaults in docs/CONSTRAINTS.md. Keep parsing simple: no new settings
dependency is needed for a handful of values.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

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

    scheduler_enabled: bool = False
    scheduler_tick_seconds: float = 1.0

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
            scheduler_enabled=_bool("SCHEDULER_ENABLED", False),
            scheduler_tick_seconds=_float("SCHEDULER_TICK_SECONDS", 1.0),
        )
