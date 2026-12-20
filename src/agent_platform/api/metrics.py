"""Prometheus `/metrics` endpoint (M3-T11)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from ..domain.clock import Clock
from ..observability.metrics import Metrics


def build_metrics_router(
    *, repository: Any, clock: Clock, metrics: Metrics
) -> APIRouter:
    router = APIRouter()

    @router.get("/metrics", response_class=Response)
    def metrics_endpoint() -> Response:
        now = clock.now()
        oldest = repository.oldest_queued_at()
        latest_heartbeat = repository.latest_running_heartbeat_at()
        inflight = repository.count_running()
        metrics.set_runtime_gauges(
            oldest_queued_age_seconds=(
                max(0.0, (now - oldest).total_seconds()) if oldest is not None else 0.0
            ),
            worker_heartbeat_age_seconds=(
                max(0.0, (now - latest_heartbeat).total_seconds())
                if latest_heartbeat is not None
                else 0.0
            ),
            worker_inflight_runs=float(inflight),
        )
        return Response(
            content=metrics.render(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    return router
