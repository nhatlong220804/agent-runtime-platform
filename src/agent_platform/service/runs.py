"""Run lifecycle service: idempotent create, guarded transitions, cancellation, recovery primitive.

State machine (M1):
    queued -> running -> succeeded | failed | timed_out | cancelled
    running -> queued   (transient failure with attempts left)
    queued -> cancelled
Terminal runs are immutable. Every transition is a guarded update on (status, row_version);
a guard miss means another writer moved the row and the update affects zero rows.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ..config import Settings
from ..domain.errors import (
    IdempotencyConflict,
    IdempotencyKeyExists,
    InvalidRequest,
    InvalidTransition,
    RunNotFound,
    TriggerKeyExists,
)
from ..domain.fingerprint import request_fingerprint
from ..domain.models import (
    EV_APPROVAL_REQUESTED,
    EV_CANCEL_REQUESTED,
    EV_CANCELLED,
    EV_FAILED,
    EV_RECOVERED,
    EV_RESUMED,
    EV_RETRY_SCHEDULED,
    EV_STARTED,
    EV_SUCCEEDED,
    EV_TIMED_OUT,
    TRIGGER_TYPES,
    Run,
    RunEvent,
    clamp_message,
    new_event,
    new_run,
    validate_create_request,
    validate_trigger_identity,
)
from ..domain.retry import deadline_for
from ..domain.status import RunStatus, is_terminal
from ..observability.metrics import Metrics, noop_metrics


@dataclass(frozen=True)
class CreateRunResult:
    run: Run
    created: bool


class RunService:
    def __init__(
        self,
        repository: Any,
        clock: Any,
        settings: Settings | None = None,
        metrics: Metrics | None = None,
    ) -> None:
        self.repo = repository
        self.clock = clock
        self.settings = settings or Settings()
        self.metrics = metrics if metrics is not None else noop_metrics()

    # -- create / read -----------------------------------------------------

    def create_run(
        self,
        *,
        agent_name: str,
        agent_version: str,
        input: dict[str, Any],
        idempotency_key: str,
        timeout_seconds: int | None = None,
        max_attempts: int | None = None,
        trigger_type: str = "api",
        trigger_key: str | None = None,
        schedule_id: str | None = None,
        trace_id: str | None = None,
        agent_version_id: str | None = None,
    ) -> CreateRunResult:
        timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else self.settings.run_default_timeout_seconds
        )
        attempts = (
            max_attempts if max_attempts is not None else self.settings.run_default_max_attempts
        )
        validate_create_request(
            agent_name=agent_name,
            agent_version=agent_version,
            input=input,
            timeout_seconds=timeout,
            max_attempts=attempts,
            idempotency_key=idempotency_key,
            max_input_bytes=self.settings.run_input_max_bytes,
        )
        validate_trigger_identity(
            trigger_type=trigger_type, trigger_key=trigger_key, schedule_id=schedule_id
        )
        if trace_id is not None and (
            not isinstance(trace_id, str) or not (1 <= len(trace_id) <= 32)
        ):
            raise InvalidRequest("trace_id must be a string of 1..32 characters")

        if trigger_key is not None:
            existing = self.repo.find_by_trigger_key(trigger_key)
            if existing is not None:
                return self._replay(
                    existing,
                    agent_name,
                    agent_version,
                    input,
                    timeout,
                    attempts,
                    trigger_type=trigger_type,
                    trigger_key=trigger_key,
                )
        existing = self.repo.find_by_idempotency(agent_name, idempotency_key)
        if existing is not None:
            return self._replay(
                existing,
                agent_name,
                agent_version,
                input,
                timeout,
                attempts,
                trigger_type=trigger_type,
                trigger_key=trigger_key,
            )

        now = self.clock.now()
        run, events = new_run(
            agent_name=agent_name,
            agent_version=agent_version,
            input=input,
            timeout_seconds=timeout,
            max_attempts=attempts,
            idempotency_key=idempotency_key,
            now=now,
            trigger_type=trigger_type,
            trigger_key=trigger_key,
            schedule_id=schedule_id,
            trace_id=trace_id,
            agent_version_id=agent_version_id,
        )
        try:
            created = self.repo.create_run(run, events)
            self.metrics.record_run_created(trigger_type)
            return CreateRunResult(run=created, created=True)
        except IdempotencyKeyExists:
            # Concurrent create with the same (agent_name, key): decide replay/conflict now.
            existing = self.repo.find_by_idempotency(agent_name, idempotency_key)
            if existing is None:
                raise
            return self._replay(
                existing,
                agent_name,
                agent_version,
                input,
                timeout,
                attempts,
                trigger_type=trigger_type,
                trigger_key=trigger_key,
            )
        except TriggerKeyExists:
            existing = (
                self.repo.find_by_trigger_key(trigger_key)
                if trigger_key is not None
                else None
            )
            if existing is None:
                raise
            return self._replay(
                existing,
                agent_name,
                agent_version,
                input,
                timeout,
                attempts,
                trigger_type=trigger_type,
                trigger_key=trigger_key,
            )

    def _replay(
        self,
        existing: Run,
        agent_name: str,
        agent_version: str,
        input: dict[str, Any],
        timeout_seconds: int,
        max_attempts: int,
        *,
        trigger_type: str = "api",
        trigger_key: str | None = None,
    ) -> CreateRunResult:
        fingerprint = request_fingerprint(
            agent_name=agent_name,
            agent_version=agent_version,
            input=input,
            timeout_seconds=timeout_seconds,
            max_attempts=max_attempts,
        )
        if (
            existing.request_hash != fingerprint
            or existing.trigger_type != trigger_type
            or (trigger_key is not None and existing.trigger_key != trigger_key)
        ):
            raise IdempotencyConflict(
                "Idempotency-Key was already used for a different request body"
            )
        return CreateRunResult(run=existing, created=False)

    def get_run(self, run_id: str) -> Run:
        run = self.repo.get_run(run_id)
        if run is None:
            raise RunNotFound(f"run {run_id} not found")
        return run

    def list_runs(
        self,
        *,
        status: str | None = None,
        agent_name: str | None = None,
        limit: int | None = None,
        offset: int = 0,
        trigger_type: str | None = None,
    ) -> tuple[list[Run], int, int, int]:
        effective_limit = self.settings.api_default_page_size if limit is None else limit
        if effective_limit < 1:
            raise InvalidRequest("limit must be >= 1")
        if effective_limit > self.settings.api_max_page_size:
            raise InvalidRequest(f"limit must be <= {self.settings.api_max_page_size}")
        if offset < 0:
            raise InvalidRequest("offset must be >= 0")
        if status is not None:
            try:
                RunStatus(status)
            except ValueError as exc:
                raise InvalidRequest(f"unknown status: {status}") from exc
        if trigger_type is not None and trigger_type not in TRIGGER_TYPES:
            raise InvalidRequest(f"unknown trigger_type: {trigger_type}")
        items, total = self.repo.list_runs(
            status=status,
            agent_name=agent_name,
            limit=effective_limit,
            offset=offset,
            trigger_type=trigger_type,
        )
        return items, total, effective_limit, offset

    def list_events(
        self,
        run_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
        after_seq: int | None = None,
    ) -> tuple[list[RunEvent], int, int, int]:
        self.get_run(run_id)  # 404 if the run does not exist
        effective_limit = self.settings.api_default_page_size if limit is None else limit
        if effective_limit < 1:
            raise InvalidRequest("limit must be >= 1")
        if effective_limit > self.settings.api_max_page_size:
            raise InvalidRequest(f"limit must be <= {self.settings.api_max_page_size}")
        if offset < 0:
            raise InvalidRequest("offset must be >= 0")
        if after_seq is not None:
            if isinstance(after_seq, bool) or not isinstance(after_seq, int) or after_seq < 0:
                raise InvalidRequest("after_seq must be >= 0")
            if offset != 0:
                raise InvalidRequest("after_seq cannot be combined with offset")
        items, total = self.repo.list_events(
            run_id, limit=effective_limit, offset=offset, after_seq=after_seq
        )
        return items, total, effective_limit, offset

    # -- trace events -------------------------------------------------------

    def record_trace_event(
        self,
        run_id: str,
        event_type: str,
        *,
        message: str | None = None,
        details: dict[str, Any] | None = None,
        code: str | None = None,
    ) -> bool:
        """Append an observational trace event during execution (no status change)."""
        run = self.repo.get_run(run_id)
        if run is None:
            return False
        event = new_event(
            run_id=run_id,
            event_type=event_type,
            created_at=self.clock.now(),
            attempt=run.attempt,
            code=code,
            message=message,
            details=details or {},
        )
        return bool(self.repo.append_events(run_id, [event]))

    # -- cancel ------------------------------------------------------------

    def cancel_run(self, run_id: str) -> Run:
        """Cancel a queued run, or flag a running one for cooperative cancellation."""
        for _ in range(5):
            run = self.get_run(run_id)
            if is_terminal(run.status):
                raise InvalidTransition(run.status, RunStatus.CANCELLED, "run is already terminal")
            now = self.clock.now()
            if run.status == RunStatus.QUEUED:
                updated = self.repo.guarded_update(
                    run.id,
                    expected_row_version=run.row_version,
                    expected_status=RunStatus.QUEUED,
                    changes={
                        "status": RunStatus.CANCELLED,
                        "finished_at": now,
                    },
                    events=[
                        new_event(
                            run_id=run.id,
                            event_type=EV_CANCELLED,
                            created_at=now,
                            from_status=RunStatus.QUEUED,
                            to_status=RunStatus.CANCELLED,
                            attempt=run.attempt,
                            details={"reason": "cancel_requested_while_queued"},
                        )
                    ],
                    now=now,
                )
                if updated is not None:
                    self._observe_terminal(now, run, "cancelled", None)
                    return updated
                continue

            if run.status == RunStatus.RUNNING:
                if run.cancel_requested:
                    return run  # idempotent: already requested
                updated = self.repo.guarded_update(
                    run.id,
                    expected_row_version=run.row_version,
                    expected_status=RunStatus.RUNNING,
                    changes={"cancel_requested": True},
                    events=[
                        new_event(
                            run_id=run.id,
                            event_type=EV_CANCEL_REQUESTED,
                            created_at=now,
                            from_status=RunStatus.RUNNING,
                            to_status=None,
                            attempt=run.attempt,
                            details={"note": "cooperative cancellation requested"},
                        )
                    ],
                    now=now,
                    bump_version=False,
                    extra_conditions={"cancel_requested": False},
                )
                if updated is not None:
                    return updated
                current = self.repo.get_run(run_id)
                if current is not None and current.cancel_requested:
                    return current
                continue

            # blocked or any other non-M1 state
            raise InvalidTransition(
                run.status, RunStatus.CANCELLED, "state is not cancellable in M1"
            )

        raise InvalidTransition(run.status, RunStatus.CANCELLED, "concurrent modification")

    # -- worker transitions (all guarded) ----------------------------------

    def claim(self, run_id: str, *, worker_id: str | None = None) -> Run | None:
        run = self.repo.get_run(run_id)
        if run is None or run.status != RunStatus.QUEUED:
            return None
        now = self.clock.now()
        if run.available_at > now:
            return None
        attempt = run.attempt + 1
        if attempt > run.max_attempts:
            return None
        lease_owner = (worker_id or self.settings.worker_id)[:128]
        lease_expires_at = now + timedelta(seconds=self.settings.lease_ttl_seconds)
        updated = self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.QUEUED,
            changes={
                "status": RunStatus.RUNNING,
                "attempt": attempt,
                "attempt_token": str(uuid.uuid4()),
                "lease_owner": lease_owner,
                "lease_expires_at": lease_expires_at,
                "started_at": now,
                "heartbeat_at": now,
                "deadline_at": deadline_for(now, run.timeout_seconds),
                "finished_at": None,
                "error_code": None,
                "error_message": None,
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_STARTED,
                    created_at=now,
                    from_status=RunStatus.QUEUED,
                    to_status=RunStatus.RUNNING,
                    attempt=attempt,
                )
            ],
            now=now,
        )
        if updated is not None:
            self.metrics.record_queue_wait(
                updated.trigger_type, (now - updated.created_at).total_seconds()
            )
        return updated

    def suspend_for_approval(
        self,
        run: Run,
        *,
        approval_id: str,
        tool_call_id: str,
        tool_name: str,
        tool_version: str,
        step: int,
        expires_at: datetime,
    ) -> Run | None:
        """Move running -> blocked, release the lease, keep attempt_token for binding."""
        if run.attempt_token is None:
            return None
        now = self.clock.now()
        state = dict(run.state or {})
        state.update(
            {
                "step_cursor": step,
                "pending_tool_call_id": tool_call_id,
                "approval_id": approval_id,
            }
        )
        return self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.RUNNING,
            changes={
                "status": RunStatus.BLOCKED,
                "lease_owner": None,
                "lease_expires_at": None,
                "state": state,
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_APPROVAL_REQUESTED,
                    created_at=now,
                    from_status=RunStatus.RUNNING,
                    to_status=RunStatus.BLOCKED,
                    attempt=run.attempt,
                    code="approval_required",
                    message=(
                        f"approval required for {tool_name}@{tool_version} step {step}"
                    ),
                    details={
                        "approval_id": approval_id,
                        "tool_call_id": tool_call_id,
                        "tool_name": tool_name,
                        "tool_version": tool_version,
                        "step": step,
                        "expires_at": expires_at.isoformat(),
                    },
                )
            ],
            now=now,
            extra_conditions={"attempt_token": run.attempt_token},
        )

    def claim_resume(
        self,
        run_id: str,
        *,
        worker_id: str | None = None,
        approval_id: str | None = None,
    ) -> Run | None:
        """Re-enter a blocked run at the same attempt token and persisted step cursor."""
        run = self.repo.get_run(run_id)
        if run is None or run.status is not RunStatus.BLOCKED or run.attempt_token is None:
            return None
        state = dict(run.state or {})
        if approval_id is not None and state.get("approval_id") != approval_id:
            return None
        now = self.clock.now()
        lease_owner = (worker_id or self.settings.worker_id)[:128]
        lease_expires_at = now + timedelta(seconds=self.settings.lease_ttl_seconds)
        return self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.BLOCKED,
            changes={
                "status": RunStatus.RUNNING,
                "lease_owner": lease_owner,
                "lease_expires_at": lease_expires_at,
                "heartbeat_at": now,
                "deadline_at": deadline_for(now, run.timeout_seconds),
                "error_code": None,
                "error_message": None,
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_RESUMED,
                    created_at=now,
                    from_status=RunStatus.BLOCKED,
                    to_status=RunStatus.RUNNING,
                    attempt=run.attempt,
                    details={
                        "approval_id": state.get("approval_id"),
                        "step_cursor": state.get("step_cursor"),
                    },
                )
            ],
            now=now,
            extra_conditions={"attempt_token": run.attempt_token},
        )

    def advance_step_cursor(
        self, run: Run, *, next_step: int, clear_pending: bool = True
    ) -> Run | None:
        """Persist the next step cursor without bumping row_version (not a status transition)."""
        if run.attempt_token is None:
            return None
        state = dict(run.state or {})
        state["step_cursor"] = next_step
        if clear_pending:
            state.pop("pending_tool_call_id", None)
            state.pop("approval_id", None)
        now = self.clock.now()
        return self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.RUNNING,
            changes={"state": state},
            events=[],
            now=now,
            bump_version=False,
            extra_conditions={"attempt_token": run.attempt_token},
        )

    def _observe_terminal(
        self,
        now: datetime,
        run: Run,
        status: str,
        error_code: str | None,
    ) -> None:
        self.metrics.record_terminal(
            status=status,
            error_code=error_code,
            duration_seconds=(now - run.created_at).total_seconds(),
            attempts=run.attempt,
        )

    def heartbeat(self, run: Run) -> bool:
        if run.attempt_token is None:
            return False
        now = self.clock.now()
        lease_expires_at = now + timedelta(seconds=self.settings.lease_ttl_seconds)
        return bool(
            self.repo.heartbeat(
                run.id,
                run.attempt_token,
                now=now,
                lease_expires_at=lease_expires_at,
            )
        )

    @staticmethod
    def _attempt_conditions(run: Run) -> dict[str, Any]:
        return {"attempt_token": run.attempt_token}

    @staticmethod
    def _clear_lease_changes() -> dict[str, Any]:
        return {"attempt_token": None, "lease_owner": None, "lease_expires_at": None}

    def complete_success(self, run: Run, output: dict[str, Any]) -> bool:
        now = self.clock.now()
        updated = self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.RUNNING,
            changes={
                "status": RunStatus.SUCCEEDED,
                "output": output,
                "finished_at": now,
                "error_code": None,
                "error_message": None,
                **self._clear_lease_changes(),
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_SUCCEEDED,
                    created_at=now,
                    from_status=RunStatus.RUNNING,
                    to_status=RunStatus.SUCCEEDED,
                    attempt=run.attempt,
                )
            ],
            now=now,
            extra_conditions=self._attempt_conditions(run),
        )
        if updated is None:
            return False
        self._observe_terminal(now, run, "succeeded", None)
        return True

    def complete_failure(self, run: Run, code: str, message: str | None) -> bool:
        now = self.clock.now()
        updated = self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.RUNNING,
            changes={
                "status": RunStatus.FAILED,
                "finished_at": now,
                "error_code": code[:64],
                "error_message": clamp_message(message),
                **self._clear_lease_changes(),
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_FAILED,
                    created_at=now,
                    from_status=RunStatus.RUNNING,
                    to_status=RunStatus.FAILED,
                    attempt=run.attempt,
                    code=code[:64],
                    message=message,
                )
            ],
            now=now,
            extra_conditions=self._attempt_conditions(run),
        )
        if updated is None:
            return False
        self._observe_terminal(now, run, "failed", code)
        return True

    def complete_timeout(self, run: Run) -> bool:
        now = self.clock.now()
        code = "runner_timeout"
        message = f"execution exceeded {run.timeout_seconds}s timeout"
        updated = self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.RUNNING,
            changes={
                "status": RunStatus.TIMED_OUT,
                "finished_at": now,
                "error_code": code,
                "error_message": message,
                **self._clear_lease_changes(),
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_TIMED_OUT,
                    created_at=now,
                    from_status=RunStatus.RUNNING,
                    to_status=RunStatus.TIMED_OUT,
                    attempt=run.attempt,
                    code=code,
                    message=message,
                )
            ],
            now=now,
            extra_conditions=self._attempt_conditions(run),
        )
        if updated is None:
            return False
        self._observe_terminal(now, run, "timed_out", code)
        return True

    def schedule_retry(
        self,
        run: Run,
        *,
        available_at: datetime,
        code: str = "runner_transient",
        message: str | None = None,
    ) -> bool:
        now = self.clock.now()
        updated = self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.RUNNING,
            changes={
                "status": RunStatus.QUEUED,
                "available_at": available_at,
                "heartbeat_at": None,
                "deadline_at": None,
                "error_code": code[:64],
                "error_message": clamp_message(message),
                **self._clear_lease_changes(),
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_RETRY_SCHEDULED,
                    created_at=now,
                    from_status=RunStatus.RUNNING,
                    to_status=RunStatus.QUEUED,
                    attempt=run.attempt,
                    code=code[:64],
                    message=message,
                    details={
                        "available_at": available_at.isoformat(),
                        "next_attempt": run.attempt + 1,
                    },
                )
            ],
            now=now,
            extra_conditions=self._attempt_conditions(run),
        )
        return updated is not None

    def finish_cancelled(self, run: Run) -> bool:
        now = self.clock.now()
        updated = self.repo.guarded_update(
            run.id,
            expected_row_version=run.row_version,
            expected_status=RunStatus.RUNNING,
            changes={
                "status": RunStatus.CANCELLED,
                "finished_at": now,
                **self._clear_lease_changes(),
            },
            events=[
                new_event(
                    run_id=run.id,
                    event_type=EV_CANCELLED,
                    created_at=now,
                    from_status=RunStatus.RUNNING,
                    to_status=RunStatus.CANCELLED,
                    attempt=run.attempt,
                    details={"reason": "cooperative_cancel"},
                )
            ],
            now=now,
            extra_conditions=self._attempt_conditions(run),
        )
        if updated is None:
            return False
        self._observe_terminal(now, run, "cancelled", None)
        return True

    # -- stale-run recovery primitive (M1; full reaper + fencing in M3) ----

    def recover_stale_runs(self, stale_after_seconds: int | None = None) -> list[str]:
        """Requeue or fail runs whose worker heartbeat went stale.

        M1 primitive: no attempt-token fencing yet. M3 replaces this with the reaper and
        the per-attempt token. Returns run ids that were requeued.
        """
        stale_after = (
            self.settings.run_stale_after_seconds
            if stale_after_seconds is None
            else stale_after_seconds
        )
        now = self.clock.now()
        cutoff = now - timedelta(seconds=stale_after)
        requeued: list[str] = []

        for candidate in self.repo.list_stale_running(cutoff):
            run = self.repo.get_run(candidate.id)
            if run is None or run.status != RunStatus.RUNNING:
                continue
            if run.heartbeat_at is None or run.heartbeat_at >= cutoff:
                continue

            if run.cancel_requested:
                self.repo.guarded_update(
                    run.id,
                    expected_row_version=run.row_version,
                    expected_status=RunStatus.RUNNING,
                    changes={
                        "status": RunStatus.CANCELLED,
                        "finished_at": now,
                        **self._clear_lease_changes(),
                    },
                    events=[
                        new_event(
                            run_id=run.id,
                            event_type=EV_RECOVERED,
                            created_at=now,
                            from_status=RunStatus.RUNNING,
                            to_status=RunStatus.CANCELLED,
                            attempt=run.attempt,
                            code="stale_heartbeat",
                        ),
                        new_event(
                            run_id=run.id,
                            event_type=EV_CANCELLED,
                            created_at=now,
                            from_status=RunStatus.RUNNING,
                            to_status=RunStatus.CANCELLED,
                            attempt=run.attempt,
                            code="stale_heartbeat",
                        ),
                    ],
                    now=now,
                )
                continue

            if run.attempt >= run.max_attempts:
                self.repo.guarded_update(
                    run.id,
                    expected_row_version=run.row_version,
                    expected_status=RunStatus.RUNNING,
                    changes={
                        "status": RunStatus.FAILED,
                        "finished_at": now,
                        "error_code": "stale_run_failed",
                        "error_message": "worker heartbeat stale after final attempt",
                        **self._clear_lease_changes(),
                    },
                    events=[
                        new_event(
                            run_id=run.id,
                            event_type=EV_RECOVERED,
                            created_at=now,
                            from_status=RunStatus.RUNNING,
                            to_status=RunStatus.FAILED,
                            attempt=run.attempt,
                            code="stale_heartbeat",
                        ),
                        new_event(
                            run_id=run.id,
                            event_type=EV_FAILED,
                            created_at=now,
                            from_status=RunStatus.RUNNING,
                            to_status=RunStatus.FAILED,
                            attempt=run.attempt,
                            code="stale_run_failed",
                        ),
                    ],
                    now=now,
                )
                continue

            updated = self.repo.guarded_update(
                run.id,
                expected_row_version=run.row_version,
                expected_status=RunStatus.RUNNING,
                changes={
                    "status": RunStatus.QUEUED,
                    "available_at": now,
                    "heartbeat_at": None,
                    "deadline_at": None,
                    **self._clear_lease_changes(),
                },
                events=[
                    new_event(
                        run_id=run.id,
                        event_type=EV_RECOVERED,
                        created_at=now,
                        from_status=RunStatus.RUNNING,
                        to_status=RunStatus.QUEUED,
                        attempt=run.attempt,
                        code="stale_heartbeat",
                    ),
                    new_event(
                        run_id=run.id,
                        event_type=EV_RETRY_SCHEDULED,
                        created_at=now,
                        from_status=RunStatus.RUNNING,
                        to_status=RunStatus.QUEUED,
                        attempt=run.attempt,
                        code="stale_heartbeat",
                        details={"available_at": now.isoformat(), "next_attempt": run.attempt + 1},
                    ),
                ],
                now=now,
            )
            if updated is not None:
                requeued.append(run.id)
        return requeued
