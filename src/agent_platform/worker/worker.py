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

from ..config import Settings
from ..domain.clock import Clock
from ..domain.models import Run
from ..domain.retry import compute_backoff
from ..service.runs import RunService
from .runner import (
    EchoRunner,
    RunContext,
    Runner,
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


class Worker:
    def __init__(
        self,
        repository: Any,
        clock: Clock,
        settings: Settings | None = None,
        runner: Runner | None = None,
        worker_id: str | None = None,
    ) -> None:
        self.repo = repository
        self.clock = clock
        self.settings = settings or Settings()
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
        else:
            raise ValueError(f"unsupported RUNNER: {self.settings.runner!r}")
        self.worker_id = worker_id or self.settings.worker_id
        self.service = RunService(self.repo, self.clock, self.settings)

    def process_run(self, run_id: str) -> WorkerOutcome:
        run = self.service.claim(run_id, worker_id=self.worker_id)
        if run is None:
            return WorkerOutcome("skipped", run_id)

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
                    )
                    heartbeat_lost_logged = True
                last_heartbeat = now

        ctx = RunContext(run=run, clock=self.clock, check_continue=check_continue)

        try:
            if should_cancel():
                raise RunnerCancelled()
            output = self.runner.run(ctx)
        except RunnerCancelled:
            return self._finish_cancel(run)
        except RunnerTimeout:
            return self._finish_timeout(run)
        except RunnerTransientError as exc:
            return self._handle_transient(run, exc)
        except RunnerPermanentError as exc:
            return self._finish_failure(run, exc.code or "runner_permanent", str(exc))
        except Exception as exc:  # unexpected runner bug: permanent, visible error class
            return self._finish_failure(run, "runner_error", f"{type(exc).__name__}: {exc}")

        # Success path: a cancellation requested before we commit wins over the result.
        if should_cancel():
            return self._finish_cancel(run)
        if run.deadline_at is not None and self.clock.now() > run.deadline_at:
            return self._finish_timeout(run)

        if not self.service.complete_success(run, output):
            return self._stale(run, "complete_success")
        return WorkerOutcome("succeeded", run_id)

    # -- outcome helpers ---------------------------------------------------

    def _stale(self, run: Run, stage: str) -> WorkerOutcome:
        logger.warning(
            "stale_worker_rejected run_id=%s attempt=%s worker_id=%s stage=%s",
            run.id,
            run.attempt,
            self.worker_id,
            stage,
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
