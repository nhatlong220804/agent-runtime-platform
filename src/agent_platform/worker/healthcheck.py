"""Container healthcheck for RQ worker roles (`python -m agent_platform.worker.healthcheck`).

An RQ worker registers itself in Redis under ``rq:worker:<name>`` with the comma-separated
``queues`` it consumes. The healthcheck passes when at least one live registration names the
queue expected by the container (``HEALTHCHECK_QUEUE``, default ``runs``); it fails when Redis
is unreachable or no worker is registered for that queue.
"""

from __future__ import annotations

import os
import sys
from typing import Any

import redis

from ..config import Settings


def _decode(value: bytes | str | None) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value or ""


def worker_health_status(redis_client: Any, queue_name: str = "runs") -> bool:
    """True when any ``rq:worker:*`` registration lists ``queue_name``."""
    try:
        for key in redis_client.scan_iter(match="rq:worker:*"):
            key_text = _decode(key)
            if not key_text.startswith("rq:worker:"):
                continue
            queues = _decode(redis_client.hget(key, "queues"))
            names = {name.strip() for name in queues.split(",") if name.strip()}
            if queue_name in names:
                return True
    except Exception:  # noqa: BLE001 - healthcheck fails closed on any Redis/scan error
        return False
    return False


def main() -> int:
    settings = Settings.from_env()
    queue_name = os.environ.get("HEALTHCHECK_QUEUE", "runs")
    try:
        client = redis.Redis.from_url(
            settings.redis_url, socket_timeout=2, socket_connect_timeout=2
        )
        healthy = worker_health_status(client, queue_name)
    except Exception as exc:  # noqa: BLE001 - report a failing healthcheck, never a traceback
        print(f"unhealthy: redis error: {exc}")
        return 1
    if healthy:
        print(f"ok: worker registered for queue {queue_name}")
        return 0
    print(f"unhealthy: no worker registered for queue {queue_name}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
