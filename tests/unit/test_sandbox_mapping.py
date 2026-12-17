from __future__ import annotations

import uuid

from agent_platform.domain.models import Run
from agent_platform.domain.status import RunStatus
from agent_platform.sandbox.contract import EgressPolicy, Limits, SandboxResult, SandboxSpec
from agent_platform.worker.sandbox_runner import SandboxTaskRunner
from agent_platform.worker.worker import Worker

IMAGE = "python:3.12-slim@sha256:" + "a" * 64


class ScriptedSandboxRunner:
    def __init__(self, results):
        self.results = list(results)
        self.specs: list[SandboxSpec] = []

    def run(self, spec: SandboxSpec) -> SandboxResult:
        self.specs.append(spec)
        return self.results.pop(0)


def create(env, input=None, timeout_seconds=30, max_attempts=3):
    payload = dict(
        agent_name="echo",
        agent_version="0.1.0",
        input=input if input is not None else {"image": IMAGE, "command": ["echo", "hi"]},
        idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
        timeout_seconds=timeout_seconds,
        max_attempts=max_attempts,
    )
    return env.service.create_run(**payload).run


def worker_for(env, sandbox_runner, limits_factory=None) -> Worker:
    task_runner = SandboxTaskRunner(sandbox_runner, limits_factory=limits_factory)
    return Worker(env.repo, env.clock, env.settings, runner=task_runner)


def event_types(env, run_id):
    events, _ = env.repo.list_events(run_id, limit=100)
    return [e.type for e in events]


def test_adapter_builds_spec_from_run(env):
    sandbox = ScriptedSandboxRunner([SandboxResult(exit_code=0)])
    seen: list[Run] = []

    def limits_factory(run: Run) -> Limits:
        seen.append(run)
        return Limits(wall_seconds=run.timeout_seconds, memory_mb=128)

    run = create(env, timeout_seconds=45)
    worker_for(env, sandbox, limits_factory=limits_factory).process_run(run.id)

    assert len(sandbox.specs) == 1
    spec = sandbox.specs[0]
    assert spec.run_id == run.id
    assert spec.attempt == 1
    assert spec.attempt_token == f"{run.id}:1"
    assert spec.image == IMAGE
    assert spec.command == ["echo", "hi"]
    assert spec.limits == Limits(wall_seconds=45, memory_mb=128)
    assert spec.workspace_in is None
    assert spec.secret_refs == []
    assert spec.egress is EgressPolicy.NONE
    assert [r.id for r in seen] == [run.id]


def test_exit_zero_maps_to_succeeded_with_output(env):
    sandbox = ScriptedSandboxRunner(
        [
            SandboxResult(
                exit_code=0,
                duration_ms=42,
                stdout_ref="store/stdout/1",
                stderr_ref="store/stderr/1",
            )
        ]
    )
    run = create(env)
    outcome = worker_for(env, sandbox).process_run(run.id)
    assert outcome.outcome == "succeeded"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.output == {
        "exit_code": 0,
        "duration_ms": 42,
        "stdout_ref": "store/stdout/1",
        "stderr_ref": "store/stderr/1",
        "stdout_truncated": False,
        "stderr_truncated": False,
        "workspace_out": None,
    }
    assert event_types(env, run.id) == [
        "run.created",
        "run.queued",
        "run.started",
        "run.succeeded",
    ]


def test_truncation_flags_are_visible_in_succeeded_output(env):
    sandbox = ScriptedSandboxRunner(
        [
            SandboxResult(
                exit_code=0,
                stdout_ref="outputs/r/1/stdout.txt",
                stderr_ref="outputs/r/1/stderr.txt",
                stdout_truncated=True,
                stderr_truncated=False,
            )
        ]
    )
    run = create(env)
    assert worker_for(env, sandbox).process_run(run.id).outcome == "succeeded"
    output = env.repo.get_run(run.id).output
    assert output["stdout_truncated"] is True
    assert output["stderr_truncated"] is False


def test_nonzero_exit_maps_to_failed_with_single_terminal(env):
    sandbox = ScriptedSandboxRunner([SandboxResult(exit_code=2)])
    run = create(env, max_attempts=3)
    outcome = worker_for(env, sandbox).process_run(run.id)
    assert outcome.outcome == "failed"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "sandbox_exit_nonzero"
    assert "2" in (final.error_message or "")
    assert final.attempt == 1
    types = event_types(env, run.id)
    assert types.count("run.failed") == 1
    assert types[-1] == "run.failed"
    assert "run.retry_scheduled" not in types


def test_timeout_maps_to_timed_out_without_retry(env):
    sandbox = ScriptedSandboxRunner([SandboxResult(exit_code=137, timed_out=True)])
    run = create(env, max_attempts=3)
    outcome = worker_for(env, sandbox).process_run(run.id)
    assert outcome.outcome == "timed_out"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.TIMED_OUT
    assert final.error_code == "runner_timeout"
    assert final.attempt == 1
    types = event_types(env, run.id)
    assert types.count("run.timed_out") == 1
    assert types[-1] == "run.timed_out"
    assert "run.failed" not in types
    assert "run.retry_scheduled" not in types


def test_oom_kill_maps_to_failed_sandbox_oom(env):
    sandbox = ScriptedSandboxRunner([SandboxResult(exit_code=137, oom_killed=True)])
    run = create(env)
    outcome = worker_for(env, sandbox).process_run(run.id)
    assert outcome.outcome == "failed"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "sandbox_oom"
    assert final.attempt == 1
    types = event_types(env, run.id)
    assert types.count("run.failed") == 1
    assert "run.timed_out" not in types


def test_image_missing_maps_to_failed_sandbox_image_missing(env):
    sandbox = ScriptedSandboxRunner([SandboxResult(error="image_missing")])
    run = create(env)
    outcome = worker_for(env, sandbox).process_run(run.id)
    assert outcome.outcome == "failed"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "sandbox_image_missing"
    types = event_types(env, run.id)
    assert types.count("run.failed") == 1
    assert "run.retry_scheduled" not in types


def test_daemon_unavailable_is_transient_and_retries(env):
    sandbox = ScriptedSandboxRunner(
        [SandboxResult(error="daemon_unavailable"), SandboxResult(exit_code=0)]
    )
    run = create(env, max_attempts=2)
    worker = worker_for(env, sandbox)

    first = worker.process_run(run.id)
    assert first.outcome == "retry_scheduled"
    after = env.repo.get_run(run.id)
    assert after.status == RunStatus.QUEUED
    events, _ = env.repo.list_events(run.id, limit=100)
    retry = [e for e in events if e.type == "run.retry_scheduled"][0]
    assert retry.code == "sandbox_daemon_unavailable"

    env.clock.advance(first.retry_delay or 0.0)
    second = worker.process_run(run.id)
    assert second.outcome == "succeeded"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.attempt == 2
    assert event_types(env, run.id).count("run.succeeded") == 1


def test_unknown_sandbox_error_maps_to_sandbox_failed(env):
    sandbox = ScriptedSandboxRunner([SandboxResult(error="sandbox_failed")])
    run = create(env)
    outcome = worker_for(env, sandbox).process_run(run.id)
    assert outcome.outcome == "failed"
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "sandbox_failed"
    assert event_types(env, run.id).count("run.failed") == 1


def test_invalid_spec_is_permanent_failure_without_calling_sandbox(env):
    sandbox = ScriptedSandboxRunner([])
    run = create(env, input={"command": ["echo", "hi"]})
    outcome = worker_for(env, sandbox).process_run(run.id)
    assert outcome.outcome == "failed"
    assert sandbox.specs == []
    final = env.repo.get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "sandbox_invalid_spec"
    assert event_types(env, run.id).count("run.failed") == 1
