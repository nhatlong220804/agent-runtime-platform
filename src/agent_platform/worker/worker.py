"""Deterministic M1 worker: claim, heartbeat, execute bounded runner, map outcome once.

Only the worker writes terminal state for an attempt it claimed, and every write goes through
the service's guarded transitions. A guard miss is reported as a stale writer: no event, no
second terminal state.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from opentelemetry.context import Context
from opentelemetry.trace import Span, set_span_in_context

from ..config import Settings
from ..domain.clock import Clock
from ..domain.models import Run
from ..domain.retry import compute_backoff
from ..observability.metrics import Metrics, noop_metrics
from ..observability.tracing import Tracing, extract_traceparent, noop_tracing
from ..service.runs import RunService
from .runner import (
    EchoRunner,
    RunContext,
    Runner,
    RunnerBlocked,
    RunnerCancelled,
    RunnerPermanentError,
    RunnerTimeout,
    RunnerTransientError,
)

logger = logging.getLogger("agent_platform.worker")


@dataclass(frozen=True)
class WorkerOutcome:
    outcome: str
    run_id: str
    retry_delay: float | None = None


@dataclass(frozen=True)
class _ExecutionResult:
    kind: str
    output: dict[str, Any] | None = None
    error: Exception | None = None


def trace_context(span: Span) -> Context:
    return set_span_in_context(span)


class Worker:
    def __init__(
        self,
        repository: Any,
        clock: Clock,
        settings: Settings | None = None,
        runner: Runner | None = None,
        worker_id: str | None = None,
        tracing: Tracing | None = None,
        metrics: Metrics | None = None,
    ) -> None:
        self.repo = repository
        self.clock = clock
        self.settings = settings or Settings()
        self.tracing = tracing or noop_tracing()
        self.metrics = metrics if metrics is not None else noop_metrics()
        if runner is not None:
            self.runner = runner
        elif self.settings.runner == "sandbox":
            from ..sandbox.docker import DockerSandboxRunner
            from .sandbox_runner import SandboxTaskRunner

            self.runner = SandboxTaskRunner(
                DockerSandboxRunner(store_dir=self.settings.store_dir)
            )
        elif self.settings.runner == "echo":
            self.runner = EchoRunner()
        elif self.settings.runner == "rag":
            from ..workloads.rag import RagWorkloadRunner

            self.runner = RagWorkloadRunner(self.repo, settings=self.settings)
        elif self.settings.runner in ("llm", "auto"):
            from ..mcp.adapters.stdio import StdioMcpAdapter
            from ..mcp.gateway import (
                DEFAULT_TOOL_TIMEOUT_SECONDS,
                DEFAULT_TOOL_TIMEOUTS,
                ToolGateway,
            )
            from .llm_runner import AutoRunner, LlmAgentRunner

            gateway = ToolGateway(
                self.repo,
                StdioMcpAdapter(),
                clock=self.clock,
                approval_ttl_seconds=self.settings.approval_ttl_seconds,
                default_timeout_seconds=DEFAULT_TOOL_TIMEOUT_SECONDS,
                tool_timeouts=DEFAULT_TOOL_TIMEOUTS,
                max_calls_per_tool_per_run=self.settings.tool_max_calls_per_run,
            )
            llm_runner = LlmAgentRunner(self.settings, gateway=gateway)
            self.runner = (
                AutoRunner(llm=llm_runner) if self.settings.runner == "auto" else llm_runner
            )
        else:
            raise ValueError(f"unsupported RUNNER: {self.settings.runner!r}")
        self.worker_id = worker_id or self.settings.worker_id
        self.service = RunService(
            self.repo, self.clock, self.settings, metrics=self.metrics
        )

    def process_run(self, run_id: str, *, traceparent: str | None = None) -> WorkerOutcome:
        parent_context = extract_traceparent(traceparent) or Context()
        with self.tracing.span(
            "worker.claim",
            attributes={"run_id": run_id},
            context=parent_context,
        ) as claim_span:
            run = self.service.claim(run_id, worker_id=self.worker_id)
            if run is None:
                claim_span.set_attribute("skipped", True)
                return WorkerOutcome("skipped", run_id)
            claim_span.set_attribute("attempt", run.attempt)
            claim_span.set_attribute("agent_name", run.agent_name)
            claim_span.set_attribute("agent_version", run.agent_version)
            claim_span.set_attribute("trigger_type", run.trigger_type)
        return self._drive_claimed(run, start_step=1, claim_span=claim_span)

    def resume_run(
        self,
        run_id: str,
        *,
        approval_id: str | None = None,
        traceparent: str | None = None,
    ) -> WorkerOutcome:
        """Resume a blocked run with the same attempt_token at its persisted step cursor."""
        parent_context = extract_traceparent(traceparent) or Context()
        with self.tracing.span(
            "worker.resume_claim",
            attributes={"run_id": run_id},
            context=parent_context,
        ) as claim_span:
            run = self.service.claim_resume(
                run_id, worker_id=self.worker_id, approval_id=approval_id
            )
            if run is None:
                claim_span.set_attribute("skipped", True)
                return WorkerOutcome("skipped", run_id)
            claim_span.set_attribute("attempt", run.attempt)
            claim_span.set_attribute("agent_name", run.agent_name)
            claim_span.set_attribute("agent_version", run.agent_version)
            claim_span.set_attribute("trigger_type", run.trigger_type)
        start_step = int((run.state or {}).get("step_cursor", 1) or 1)
        return self._drive_claimed(run, start_step=start_step, claim_span=claim_span)

    def _drive_claimed(
        self, run: Run, *, start_step: int, claim_span: Span
    ) -> WorkerOutcome:
        run_id = run.id
        attrs = {
            "run_id": run.id,
            "attempt": run.attempt,
            "agent_name": run.agent_name,
            "agent_version": run.agent_version,
            "trigger_type": run.trigger_type,
        }
        claim_context = trace_context(claim_span)
        last_heartbeat = self.clock.now()
        heartbeat_lost_logged = False

        def should_cancel() -> bool:
            current = self.repo.get_run(run_id)
            return bool(current is not None and current.cancel_requested)

        def check_continue() -> None:
            nonlocal last_heartbeat, heartbeat_lost_logged
            current = self.repo.get_run(run_id)
            if current is not None and current.cancel_requested:
                raise RunnerCancelled()
            now = self.clock.now()
            if run.deadline_at is not None and now > run.deadline_at:
                raise RunnerTimeout()
            if (now - last_heartbeat).total_seconds() >= self.settings.heartbeat_seconds:
                if not self.service.heartbeat(run) and not heartbeat_lost_logged:
                    logger.warning(
                        "stale_worker_rejected run_id=%s attempt=%s worker_id=%s stage=heartbeat",
                        run.id,
                        run.attempt,
                        self.worker_id,
                        extra={
                            "event": "stale_worker_rejected",
                            "run_id": run.id,
                            "attempt": run.attempt,
                            "worker_id": self.worker_id,
                            "stage": "heartbeat",
                        },
                    )
                    heartbeat_lost_logged = True
                last_heartbeat = now

        def emit_event(event_type: str, **kwargs: Any) -> None:
            self.service.record_trace_event(run_id, event_type, **kwargs)

        ctx = RunContext(
            run=run,
            clock=self.clock,
            check_continue=check_continue,
            start_step=start_step,
            emit_event=emit_event,
        )
        with self.tracing.span(
            "sandbox.execute", attributes=attrs, context=claim_context
        ) as execute_span:
            execution = self._execute(ctx, should_cancel)
            if execution.kind != "success":
                execute_span.set_attribute("error_code", self._execution_error_code(execution))

        with self.tracing.span(
            "worker.complete",
            attributes=attrs,
            context=trace_context(execute_span),
        ) as complete_span:
            outcome = self._finalize(run, execution)
            complete_span.set_attribute("outcome", outcome.outcome)
            return outcome

    def _execute(self, ctx: RunContext, should_cancel: Any) -> _ExecutionResult:
        run = ctx.run
        try:
            if should_cancel():
                raise RunnerCancelled()
            output = self.runner.run(ctx)
        except RunnerCancelled:
            return _ExecutionResult("cancelled")
        except RunnerTimeout:
            return _ExecutionResult("timeout")
        except RunnerBlocked:
            return _ExecutionResult("blocked")
        except RunnerTransientError as exc:
            return _ExecutionResult("transient", error=exc)
        except RunnerPermanentError as exc:
            return _ExecutionResult("permanent", error=exc)
        except Exception as exc:  # unexpected runner bug: permanent, visible error class
            return _ExecutionResult("unexpected", error=exc)

        # Success path: a cancellation requested before we commit wins over the result.
        if should_cancel():
            return _ExecutionResult("cancelled")
        if run.deadline_at is not None and self.clock.now() > run.deadline_at:
            return _ExecutionResult("timeout")
        return _ExecutionResult("success", output=output)

    def _finalize(self, run: Run, execution: _ExecutionResult) -> WorkerOutcome:
        if execution.kind == "blocked":
            return WorkerOutcome("blocked", run.id)
        if execution.kind == "cancelled":
            return self._finish_cancel(run)
        if execution.kind == "timeout":
            return self._finish_timeout(run)
        if execution.kind == "transient":
            assert isinstance(execution.error, RunnerTransientError)
            return self._handle_transient(run, execution.error)
        if execution.kind == "permanent":
            assert isinstance(execution.error, RunnerPermanentError)
            return self._finish_failure(
                run, execution.error.code or "runner_permanent", str(execution.error)
            )
        if execution.kind == "unexpected":
            assert execution.error is not None
            return self._finish_failure(
                run, "runner_error", f"{type(execution.error).__name__}: {execution.error}"
            )
        assert execution.output is not None
        if not self.service.complete_success(run, execution.output):
            return self._stale(run, "complete_success")
        return WorkerOutcome("succeeded", run.id)

    @staticmethod
    def _execution_error_code(execution: _ExecutionResult) -> str:
        if execution.kind == "blocked":
            return "approval_required"
        if execution.kind == "cancelled":
            return "runner_cancelled"
        if execution.kind == "timeout":
            return "runner_timeout"
        if execution.kind == "transient":
            error = execution.error
            return str(getattr(error, "code", None) or "runner_transient")
        if execution.kind == "permanent":
            error = execution.error
            return str(getattr(error, "code", None) or "runner_permanent")
        if execution.kind == "unexpected":
            return "runner_error"
        return "ok"

    # -- outcome helpers ---------------------------------------------------

    def _stale(self, run: Run, stage: str) -> WorkerOutcome:
        logger.warning(
            "stale_worker_rejected run_id=%s attempt=%s worker_id=%s stage=%s",
            run.id,
            run.attempt,
            self.worker_id,
            stage,
            extra={
                "event": "stale_worker_rejected",
                "run_id": run.id,
                "attempt": run.attempt,
                "worker_id": self.worker_id,
                "stage": stage,
            },
        )
        return WorkerOutcome("stale", run.id)

    def _finish_cancel(self, run: Run) -> WorkerOutcome:
        if not self.service.finish_cancelled(run):
            return self._stale(run, "finish_cancelled")
        return WorkerOutcome("cancelled", run.id)

    def _finish_timeout(self, run: Run) -> WorkerOutcome:
        if not self.service.complete_timeout(run):
            return self._stale(run, "complete_timeout")
        return WorkerOutcome("timed_out", run.id)

    def _finish_failure(self, run: Run, code: str, message: str) -> WorkerOutcome:
        if not self.service.complete_failure(run, code, message):
            return self._stale(run, "complete_failure")
        return WorkerOutcome("failed", run.id)

    def _handle_transient(self, run: Run, exc: RunnerTransientError) -> WorkerOutcome:
        if run.attempt < run.max_attempts:
            delay = compute_backoff(
                run.attempt,
                self.settings.run_retry_base_seconds,
                self.settings.run_retry_cap_seconds,
            )
            available_at = self.clock.now() + timedelta(seconds=delay)
            ok = self.service.schedule_retry(
                run,
                available_at=available_at,
                code=exc.code or "runner_transient",
                message=str(exc),
            )
            if ok:
                return WorkerOutcome("retry_scheduled", run.id, retry_delay=delay)
            return self._stale(run, "schedule_retry")
        return self._finish_failure(run, "runner_exhausted", f"attempts exhausted: {exc}")
