"""OpenTelemetry tracing setup and W3C traceparent helpers (M3-T10).

One trace per run creation: `run.create` root, `queue.enqueue` child, then the worker receives
the `traceparent` through RQ job metadata and creates `worker.claim` → `sandbox.execute` →
`worker.complete` spans. When no traceparent is present the worker starts a new trace and links
it by `run_id` attributes (documented fallback).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider as SdkTracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
)
from opentelemetry.trace import (
    NoOpTracerProvider,
    Span,
    SpanKind,
    Status,
    StatusCode,
    Tracer,
    TracerProvider,
)
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

DEFAULT_SERVICE_NAME = "agent-platform"
_PROPAGATOR = TraceContextTextMapPropagator()
_NOOP: Tracing | None = None


class Tracing:
    def __init__(
        self,
        provider: TracerProvider,
        *,
        service_name: str = DEFAULT_SERVICE_NAME,
    ) -> None:
        self.provider = provider
        self.service_name = service_name
        self.tracer: Tracer = provider.get_tracer(service_name)

    @contextmanager
    def span(
        self,
        name: str,
        *,
        attributes: dict[str, Any] | None = None,
        context: Context | None = None,
        kind: SpanKind = SpanKind.INTERNAL,
    ) -> Iterator[Span]:
        attrs = {key: value for key, value in (attributes or {}).items() if value is not None}
        kwargs: dict[str, Any] = {
            "attributes": attrs,
            "kind": kind,
            "record_exception": False,
            "set_status_on_exception": False,
        }
        if context is not None:
            kwargs["context"] = context
        with self.tracer.start_as_current_span(name, **kwargs) as current:
            try:
                yield current
            except Exception as exc:
                code = getattr(exc, "code", None) or type(exc).__name__
                current.set_attribute("error_code", str(code)[:64])
                current.set_status(Status(StatusCode.ERROR, str(code)[:64]))
                raise

    def current_trace_id(self) -> str | None:
        span_context = trace.get_current_span().get_span_context()
        if not span_context.is_valid:
            return None
        return f"{span_context.trace_id:032x}"

    def force_flush(self, timeout_millis: int = 1000) -> bool:
        flush = getattr(self.provider, "force_flush", None)
        if callable(flush):
            return bool(flush(timeout_millis))
        return True

    def shutdown(self) -> None:
        shutdown = getattr(self.provider, "shutdown", None)
        if callable(shutdown):
            shutdown()


def noop_tracing() -> Tracing:
    global _NOOP
    if _NOOP is None:
        _NOOP = Tracing(NoOpTracerProvider())
    return _NOOP


def create_tracing(
    *,
    exporter: SpanExporter | None = None,
    service_name: str = DEFAULT_SERVICE_NAME,
) -> Tracing:
    provider = SdkTracerProvider(resource=Resource.create({"service.name": service_name}))
    if exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter))
    return Tracing(provider, service_name=service_name)


def tracing_from_settings(settings: Any) -> Tracing:
    if not getattr(settings, "otel_enabled", False):
        return noop_tracing()
    provider = SdkTracerProvider(
        resource=Resource.create({"service.name": DEFAULT_SERVICE_NAME})
    )
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or os.environ.get(
        "OTEL_EXPORTER_OTLP_ENDPOINT"
    )
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    return Tracing(provider)


def current_traceparent() -> str | None:
    span_context = trace.get_current_span().get_span_context()
    if not span_context.is_valid:
        return None
    flags = int(span_context.trace_flags) & 0xFF
    return (
        f"00-{span_context.trace_id:032x}-{span_context.span_id:016x}-{flags:02x}"
    )


def extract_traceparent(traceparent: str | None) -> Context | None:
    if not traceparent or not isinstance(traceparent, str):
        return None
    extracted = _PROPAGATOR.extract(carrier={"traceparent": traceparent})
    span_context = trace.get_current_span(extracted).get_span_context()
    if not span_context.is_valid:
        return None
    return extracted
