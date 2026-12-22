from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import timedelta

import pytest

from agent_platform.domain.status import RunStatus
from agent_platform.worker.runner import (
    RunContext,
    RunnerPermanentError,
    RunnerTransientError,
)
from agent_platform.worker.worker import Worker


def create(env, **over):
    payload = dict(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
        idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
        timeout_seconds=30,
        max_attempts=3,
    )
    payload.update(over)
    return env.service.create_run(**payload).run


def worker_for(env, runner=None) -> Worker:
    return Worker(env.repo, env.clock, env.settings, runner=runner)


def event_types(env, run_id):
    events, _ = env.repo.list_events(run_id, limit=100)
    return [e.type for e in events]


def test_success_path(env):
    run = create(env)
    outcome = worker_for(env).process_run(run.id)
    assert outcome.outcome == "succeeded"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.attempt == 1
    assert final.output == {"message": "hi", "echo": True, "work_seconds": 0.0}
    assert final.finished_at is not None
    assert event_types(env, run.id) == [
        "run.created",
        "run.queued",
        "run.started",
        "run.succeeded",
    ]


def test_transient_failure_retries_with_backoff_then_succeeds(env):
    run = create(env, input={"message": "hi", "fail_times": 1}, max_attempts=3)
    worker = worker_for(env)

    first = worker.process_run(run.id)
    assert first.outcome == "retry_scheduled"
    assert first.retry_delay == 1.0
    after_first = env.repo.get_run(run.id)
    assert after_first.status == RunStatus.QUEUED
    assert after_first.attempt == 1

    # Backoff has not elapsed: a job runs, sees not-yet-available, does nothing.
    assert worker.process_run(run.id).outcome == "skipped"
    assert env.repo.get_run(run.id).attempt == 1

    env.clock.advance(1.0)
    second = worker.process_run(run.id)
    assert second.outcome == "succeeded"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.attempt == 2
    types = event_types(env, run.id)
    assert types.count("run.retry_scheduled") == 1
    assert types.count("run.started") == 2
    assert types[-1] == "run.succeeded"


def test_exhausted_attempts_end_failed(env):
    run = create(env, input={"message": "hi", "fail_times": 5}, max_attempts=3)
    worker = worker_for(env)

    assert worker.process_run(run.id).outcome == "retry_scheduled"
    env.clock.advance(1.0)
    assert worker.process_run(run.id).outcome == "retry_scheduled"
    env.clock.advance(2.0)
    last = worker.process_run(run.id)
    assert last.outcome == "failed"

    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "runner_exhausted"
    assert final.attempt == 3
    types = event_types(env, run.id)
    assert types.count("run.started") == 3
    assert types.count("run.retry_scheduled") == 2
    assert types[-1] == "run.failed"


class PermanentRunner:
    def run(self, ctx: RunContext):
        raise RunnerPermanentError("cannot do that")


class UnexpectedRunner:
    def run(self, ctx: RunContext):
        raise ZeroDivisionError("bug in runner")


class CancelDuringRun:
    def __init__(self, env):
        self.env = env

    def run(self, ctx: RunContext):
        self.env.service.cancel_run(ctx.run.id)
        ctx.check_continue()  # reads cancel_requested -> raises RunnerCancelled
        return {"never": True}


class RaceWithTimeout:
    def __init__(self, env):
        self.env = env

    def run(self, ctx: RunContext):
        # Another actor terminates the run while this attempt is executing.
        assert self.env.service.complete_timeout(ctx.run) is True
        return {"late": True}


def test_permanent_failure_does_not_retry(env):
    run = create(env)
    outcome = worker_for(env, runner=PermanentRunner()).process_run(run.id)
    assert outcome.outcome == "failed"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "runner_permanent"
    assert final.attempt == 1
    assert "run.retry_scheduled" not in event_types(env, run.id)


def test_unexpected_runner_exception_is_failed_with_error_class(env):
    run = create(env)
    outcome = worker_for(env, runner=UnexpectedRunner()).process_run(run.id)
    assert outcome.outcome == "failed"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "runner_error"
    assert "ZeroDivisionError" in (final.error_message or "")


def test_timeout_marks_timed_out_without_retry(env):
    run = create(env, input={"message": "hi", "work_seconds": 5.0}, timeout_seconds=1)
    outcome = worker_for(env).process_run(run.id)
    assert outcome.outcome == "timed_out"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.TIMED_OUT
    assert final.error_code == "runner_timeout"
    assert final.attempt == 1
    assert "run.retry_scheduled" not in event_types(env, run.id)


def test_cancel_queued_run_is_skipped(env):
    run = create(env)
    env.service.cancel_run(run.id)
    outcome = worker_for(env).process_run(run.id)
    assert outcome.outcome == "skipped"
    assert env.repo.get_run(run.id).status == RunStatus.CANCELLED
    assert env.repo.get_run(run.id).attempt == 0


def test_cancel_requested_while_running_finishes_cancelled(env):
    run = create(env, input={"message": "hi", "work_seconds": 5.0}, timeout_seconds=30)
    worker = worker_for(env, runner=CancelDuringRun(env))
    outcome = worker.process_run(run.id)
    assert outcome.outcome == "cancelled"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.CANCELLED
    assert final.cancel_requested is True
    types = event_types(env, run.id)
    assert "run.cancel_requested" in types and types[-1] == "run.cancelled"


def test_stale_writer_is_reported_and_cannot_emit_second_terminal(env):
    run = create(env)
    outcome = worker_for(env, runner=RaceWithTimeout(env)).process_run(run.id)
    assert outcome.outcome == "stale"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.TIMED_OUT
    types = event_types(env, run.id)
    assert types[-1] == "run.timed_out"
    assert "run.succeeded" not in types


def test_second_worker_skips_finished_run(env):
    run = create(env)
    assert worker_for(env).process_run(run.id).outcome == "succeeded"
    assert worker_for(env).process_run(run.id).outcome == "skipped"
    final = env.repo.get_run(run.id)
    assert final.attempt == 1
    assert event_types(env, run.id).count("run.succeeded") == 1


def test_heartbeat_advances_during_long_echo_run(env):
    # Default HEARTBEAT_SECONDS is 5; a 6.5 s virtual run must heartbeat at least once.
    run = create(env, input={"message": "hi", "work_seconds": 6.5}, timeout_seconds=30)
    outcome = worker_for(env).process_run(run.id)
    assert outcome.outcome == "succeeded"
    final = env.repo.get_run(run.id)
    assert final.heartbeat_at is not None and final.started_at is not None
    assert final.heartbeat_at > final.started_at
    assert final.attempt_token is None
    assert final.lease_owner is None and final.lease_expires_at is None


def test_heartbeat_interval_comes_from_settings(env):
    run = create(env, input={"message": "hi", "work_seconds": 1.5}, timeout_seconds=30)
    settings = replace(env.settings, heartbeat_seconds=0.5)
    worker = Worker(env.repo, env.clock, settings)
    outcome = worker.process_run(run.id)
    assert outcome.outcome == "succeeded"
    final = env.repo.get_run(run.id)
    assert final.heartbeat_at is not None and final.started_at is not None
    assert final.heartbeat_at > final.started_at


def test_zombie_worker_logs_stale_worker_rejected_and_emits_no_terminal(env, caplog):
    run = create(env)

    class LoseTokenBeforeFinish:
        def run(self, ctx):
            # Simulate a takeover that keeps row_version: only the fencing token changes.
            env.repo.guarded_update(
                ctx.run.id,
                expected_row_version=ctx.run.row_version,
                expected_status=RunStatus.RUNNING,
                changes={"attempt_token": "99999999-9999-4999-8999-999999999999"},
                events=[],
                now=env.clock.now(),
                bump_version=False,
            )
            return {"late": True}

    with caplog.at_level("WARNING", logger="agent_platform.worker"):
        outcome = worker_for(env, runner=LoseTokenBeforeFinish()).process_run(run.id)
    assert outcome.outcome == "stale"
    messages = [record.getMessage() for record in caplog.records]
    assert any(
        "stale_worker_rejected" in msg
        and run.id in msg
        and "attempt=1" in msg
        and "complete_success" in msg
        for msg in messages
    ), messages
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.RUNNING
    assert final.attempt_token == "99999999-9999-4999-8999-999999999999"
    assert event_types(env, run.id) == ["run.created", "run.queued", "run.started"]


def test_lost_heartbeat_logs_stale_worker_rejected(env, caplog):
    run = create(env)

    class LoseTokenThenHeartbeat:
        def run(self, ctx):
            env.repo.guarded_update(
                ctx.run.id,
                expected_row_version=ctx.run.row_version,
                expected_status=RunStatus.RUNNING,
                changes={"attempt_token": "99999999-9999-4999-8999-999999999999"},
                events=[],
                now=env.clock.now(),
                bump_version=False,
            )
            env.clock.advance(5)  # reach heartbeat interval
            ctx.check_continue()
            return {"late": True}

    with caplog.at_level("WARNING", logger="agent_platform.worker"):
        outcome = worker_for(env, runner=LoseTokenThenHeartbeat()).process_run(run.id)
    assert outcome.outcome == "stale"
    messages = [record.getMessage() for record in caplog.records]
    assert any("stale_worker_rejected" in msg and "heartbeat" in msg for msg in messages), (
        messages
    )
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.RUNNING
    assert event_types(env, run.id) == ["run.created", "run.queued", "run.started"]


class TransientThenOk:
    def __init__(self):
        self.calls = 0

    def run(self, ctx: RunContext):
        self.calls += 1
        if self.calls == 1:
            raise RunnerTransientError("first call fails")
        return {"calls": self.calls}


def test_custom_runner_transient_then_success(env):
    run = create(env, max_attempts=2)
    worker = worker_for(env, runner=TransientThenOk())
    assert worker.process_run(run.id).outcome == "retry_scheduled"
    env.clock.advance(1.0)
    assert worker.process_run(run.id).outcome == "succeeded"
    assert env.repo.get_run(run.id).output == {"calls": 2}


def test_unknown_runner_config_is_rejected(env):
    settings = replace(env.settings, runner="unknown-runner")
    with pytest.raises(ValueError, match="unsupported RUNNER"):
        Worker(env.repo, env.clock, settings)


def test_worker_suspended_for_approval_cannot_emit_terminal(env, caplog):
    run = create(env)
    approval_id = str(uuid.uuid4())
    tool_call_id = str(uuid.uuid4())
    expires_at = env.clock.now() + timedelta(seconds=60)

    class SuspendingRunner:
        def run(self, ctx):
            suspended = env.service.suspend_for_approval(
                ctx.run,
                approval_id=approval_id,
                tool_call_id=tool_call_id,
                tool_name="search_policy",
                tool_version="1.0.0",
                step=1,
                expires_at=expires_at,
            )
            assert suspended is not None
            assert suspended.status == RunStatus.BLOCKED
            return {"should_not_persist": True}

    outcome = worker_for(env, runner=SuspendingRunner()).process_run(run.id)
    assert outcome.outcome == "stale"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.BLOCKED
    assert final.attempt_token is not None
    assert final.lease_owner is None and final.lease_expires_at is None
    assert final.output is None
    assert event_types(env, run.id) == [
        "run.created",
        "run.queued",
        "run.started",
        "approval.requested",
    ]
    assert "stale_worker_rejected" in caplog.text
