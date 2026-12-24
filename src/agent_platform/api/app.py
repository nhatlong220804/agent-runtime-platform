"""FastAPI application factory for the M1 run API.

Run with: uvicorn agent_platform.api.app:create_app --factory --host 0.0.0.0 --port 8000

Tests inject in-memory repository / fake queue / fake clock into create_app(); production
wiring reads DATABASE_URL and REDIS_URL from the environment.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import FastAPI, Header, Query, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from ..config import Settings
from ..db.repository import SqlRepository, make_engine, make_session_factory
from ..diff.service import DiffService
from ..domain.clock import Clock, SystemClock
from ..domain.errors import DomainError, InvalidRequest, QueueUnavailable, RunNotFound
from ..domain.models import chat_trigger_key
from ..fixtures.service import FixtureSetService
from ..mcp.gateway import (
    DEFAULT_TOOL_TIMEOUT_SECONDS,
    DEFAULT_TOOL_TIMEOUTS,
    ToolGateway,
)
from ..mcp.registry import McpRegistry
from ..model.budgets import BudgetService
from ..model.gateway import ModelGateway
from ..model.pricing import pricing_from_json
from ..observability.logs import configure_json_logging
from ..observability.metrics import Metrics
from ..observability.tracing import Tracing, tracing_from_settings
from ..policy.approvals import ApprovalService
from ..policy.service import PolicyService
from ..service.queue import Queue, RQQueue
from ..service.runs import RunService
from ..service.schedules import ScheduleService
from ..versions.service import VersionService
from .approvals import build_approvals_router
from .audit import build_audit_router
from .budgets import build_budgets_router
from .diffs import build_diffs_router
from .events import build_events_router
from .fixtures import build_fixtures_router
from .mcp import build_mcp_router
from .metrics import build_metrics_router
from .policies import build_policies_router
from .schedules import build_schedule_router
from .schemas import (
    RunCreateRequest,
    RunEventListOut,
    RunListOut,
    RunOut,
    to_event_out,
    to_run_out,
)
from .tool_calls import build_tool_calls_router
from .versions import build_versions_router
from .webhooks import build_webhook_router

SQL_UNAVAILABLE = "database_unavailable"


def _require_uuid(value: str) -> str:
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError, TypeError) as exc:
        raise RunNotFound(f"run {value} not found") from exc


def create_app(
    *,
    settings: Settings | None = None,
    repository: Any = None,
    queue: Queue | None = None,
    clock: Clock | None = None,
    tracing: Tracing | None = None,
    metrics: Metrics | None = None,
    mcp_adapter: Any = None,
    model_provider: Any = None,
    model_pricing: Any = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if settings.log_json:
        configure_json_logging(component="api")
    clock = clock or SystemClock()
    tracing = tracing or tracing_from_settings(settings)
    metrics = metrics if metrics is not None else Metrics()

    engine = None
    if repository is None:
        engine = make_engine(settings.database_url)
        repository = SqlRepository(make_session_factory(engine))
    if queue is None:
        queue = RQQueue(settings.redis_url)

    service = RunService(repository, clock, settings, metrics=metrics)
    schedule_service = ScheduleService(repository, clock, settings)
    version_service = VersionService(repository, clock)
    fixture_service = FixtureSetService(repository, clock, settings)
    diff_service = DiffService(repository, clock, settings, queue=queue)
    if mcp_adapter is None:
        from ..mcp.adapters.stdio import StdioMcpAdapter

        mcp_adapter = StdioMcpAdapter()
    mcp_registry = McpRegistry(repository, adapter=mcp_adapter, clock=clock)
    policy_service = PolicyService(repository, clock=clock)
    approval_service = ApprovalService(repository, clock=clock, queue=queue)
    pricing = (
        model_pricing
        if model_pricing is not None
        else pricing_from_json(settings.model_pricing_json)
    )
    budget_service = BudgetService(repository, clock, settings, pricing=pricing)
    model_gateway = ModelGateway(
        repository,
        clock,
        settings,
        pricing=pricing,
        provider=model_provider,
        budget_service=budget_service,
    )
    tool_gateway = ToolGateway(
        repository,
        adapter=mcp_adapter,
        clock=clock,
        policy_service=policy_service,
        approval_service=approval_service,
        approval_ttl_seconds=settings.approval_ttl_seconds,
        run_service=service,
        default_timeout_seconds=DEFAULT_TOOL_TIMEOUT_SECONDS,
        tool_timeouts=DEFAULT_TOOL_TIMEOUTS,
        max_calls_per_tool_per_run=settings.tool_max_calls_per_run,
    )

    app = FastAPI(
        title="Agent Runtime Platform",
        version="0.1.0",
        description=(
            "M1 durable run foundation: idempotent run creation, explicit lifecycle states, "
            "bounded retries, cancellation and event history."
        ),
    )
    app.state.settings = settings
    app.state.repository = repository
    app.state.queue = queue
    app.state.clock = clock
    app.state.service = service
    app.state.schedule_service = schedule_service
    app.state.version_service = version_service
    app.state.fixture_service = fixture_service
    app.state.diff_service = diff_service
    app.state.mcp_registry = mcp_registry
    app.state.policy_service = policy_service
    app.state.approval_service = approval_service
    app.state.budget_service = budget_service
    app.state.model_gateway = model_gateway
    app.state.tool_gateway = tool_gateway
    app.state.tracing = tracing
    app.state.metrics = metrics
    app.state.engine = engine

    @app.middleware("http")
    async def metrics_middleware(request: Request, call_next: Any) -> Any:
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            metrics.observe_request(
                request.method,
                "unmatched",
                "500",
                time.perf_counter() - started,
            )
            raise
        route = request.scope.get("route")
        route_path = getattr(route, "path", None) or "unmatched"
        metrics.observe_request(
            request.method,
            route_path,
            str(response.status_code),
            time.perf_counter() - started,
        )
        return response

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        error: dict[str, Any] = {"code": exc.code, "message": exc.message}
        if hasattr(exc, "from_status"):
            error["details"] = {"from": exc.from_status, "to": exc.to_status}
        return JSONResponse(status_code=exc.http_status, content={"error": error})

    @app.exception_handler(SQLAlchemyError)
    async def _db_error(_: Request, exc: SQLAlchemyError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={
                "error": {
                    "code": SQL_UNAVAILABLE,
                    "message": "database is unavailable",
                }
            },
        )

    # -- runs --------------------------------------------------------------

    @app.post("/runs", response_model=RunOut, status_code=201)
    def create_run(
        payload: RunCreateRequest,
        response: Response,
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        trigger_type: str = Query(default="api"),
    ) -> RunOut:
        if idempotency_key is None:
            raise InvalidRequest("Idempotency-Key header is required")
        if trigger_type not in {"api", "chat"}:
            raise InvalidRequest("trigger_type must be 'api' or 'chat' on POST /runs")
        trigger_key = (
            chat_trigger_key(payload.agent_name, idempotency_key)
            if trigger_type == "chat"
            else None
        )
        with tracing.span(
            "run.create",
            attributes={
                "agent_name": payload.agent_name,
                "agent_version": payload.agent_version,
                "trigger_type": trigger_type,
            },
        ) as span:
            result = service.create_run(
                agent_name=payload.agent_name,
                agent_version=payload.agent_version,
                input=payload.input.model_dump(),
                idempotency_key=idempotency_key,
                timeout_seconds=payload.timeout_seconds,
                max_attempts=payload.max_attempts,
                trigger_type=trigger_type,
                trigger_key=trigger_key,
                trace_id=tracing.current_trace_id(),
            )
            span.set_attribute("run_id", result.run.id)
            if result.created:
                with tracing.span(
                    "queue.enqueue", attributes={"run_id": result.run.id}
                ):
                    try:
                        queue.enqueue(result.run.id)
                    except QueueUnavailable as exc:
                        raise QueueUnavailable(
                            f"run stored as queued but queue dispatch failed: {exc}"
                        ) from exc
                response.status_code = 201
            else:
                response.status_code = 200
        return to_run_out(result.run)

    @app.get("/runs", response_model=RunListOut)
    def list_runs(
        status: str | None = Query(default=None),
        agent_name: str | None = Query(default=None),
        trigger_type: str | None = Query(default=None),
        limit: int | None = Query(default=None, ge=1),
        offset: int = Query(default=0, ge=0),
    ) -> RunListOut:
        items, total, effective_limit, effective_offset = service.list_runs(
            status=status,
            agent_name=agent_name,
            trigger_type=trigger_type,
            limit=limit,
            offset=offset,
        )
        return RunListOut(
            items=[to_run_out(r) for r in items],
            limit=effective_limit,
            offset=effective_offset,
            count=total,
        )

    @app.get("/runs/{run_id}", response_model=RunOut)
    def get_run(run_id: str) -> RunOut:
        return to_run_out(service.get_run(_require_uuid(run_id)))

    @app.get("/runs/{run_id}/events", response_model=RunEventListOut)
    def list_events(
        run_id: str,
        limit: int | None = Query(default=None, ge=1),
        offset: int = Query(default=0, ge=0),
        after_seq: int | None = Query(default=None, ge=0),
    ) -> RunEventListOut:
        run = _require_uuid(run_id)
        items, total, effective_limit, effective_offset = service.list_events(
            run, limit=limit, offset=offset, after_seq=after_seq
        )
        return RunEventListOut(
            items=[to_event_out(e) for e in items],
            limit=effective_limit,
            offset=effective_offset,
            count=total,
            after_seq=after_seq,
        )

    @app.post("/runs/{run_id}/cancel", response_model=RunOut)
    def cancel_run(run_id: str) -> RunOut:
        return to_run_out(service.cancel_run(_require_uuid(run_id)))

    app.include_router(build_schedule_router(service=schedule_service))
    app.include_router(build_versions_router(service=version_service))
    app.include_router(build_fixtures_router(service=fixture_service))
    app.include_router(build_diffs_router(service=diff_service))
    app.include_router(build_mcp_router(registry=mcp_registry))
    app.include_router(build_policies_router(service=policy_service))
    app.include_router(build_approvals_router(service=approval_service))
    app.include_router(build_budgets_router(service=budget_service))
    app.include_router(build_audit_router(repository=repository, service=service))
    app.include_router(build_tool_calls_router(gateway=tool_gateway))
    app.include_router(build_events_router(service=service, settings=settings))
    app.include_router(
        build_metrics_router(repository=repository, clock=clock, metrics=metrics)
    )
    app.include_router(
        build_webhook_router(
            service=service,
            queue=queue,
            clock=clock,
            settings=settings,
            tracing=tracing,
        )
    )

    # -- health ------------------------------------------------------------

    @app.get("/health/live")
    def health_live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready")
    def health_ready() -> JSONResponse:
        try:
            db_ok = bool(repository.ping())
        except Exception:
            db_ok = False
        try:
            queue_ok = bool(queue.ping())
        except Exception:
            queue_ok = False
        checks = {
            "database": "ok" if db_ok else "error",
            "queue": "ok" if queue_ok else "error",
        }
        if db_ok and queue_ok:
            return JSONResponse(status_code=200, content={"status": "ok", "checks": checks})
        return JSONResponse(status_code=503, content={"status": "degraded", "checks": checks})

    return app
