"""M5-T04 unit tests: diff job service, controlled run sets and state machine."""

from __future__ import annotations

import uuid

import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.diff.errors import DiffNotFound
from agent_platform.diff.service import DiffService
from agent_platform.diff.worker import DiffWorker
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import InvalidRequest, QueueUnavailable
from agent_platform.domain.models import RunStatus
from agent_platform.fixtures.errors import FixtureSetNotFound
from agent_platform.fixtures.service import FixtureSetService
from agent_platform.versions.errors import AgentVersionNotFound
from agent_platform.versions.service import VersionService
from agent_platform.worker.runner import RunnerPermanentError
from agent_platform.worker.worker import Worker

PROMPT_REF = "sha256:" + "a" * 64


class RecordingQueue:
    """Records diff and run enqueues without executing runs."""

    def __init__(self) -> None:
        self.enqueued_diffs: list[str] = []
        self.enqueued: list[tuple[str, float]] = []

    def enqueue_diff(self, diff_id: str) -> None:
        self.enqueued_diffs.append(diff_id)

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append((run_id, delay_seconds))


class FailingRunQueue(RecordingQueue):
    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        raise QueueUnavailable("queue down (fake)")


class FailingDiffQueue(RecordingQueue):
    def enqueue_diff(self, diff_id: str) -> None:
        raise QueueUnavailable("diff queue down (fake)")


class ScriptedRunner:
    """Fails selected runs so partial vs wholesale failure can be tested."""

    def __init__(
        self,
        *,
        fail_base_all: bool = False,
        fail_candidate_all: bool = False,
        fail_bad_base: bool = False,
    ) -> None:
        self.fail_base_all = fail_base_all
        self.fail_candidate_all = fail_candidate_all
        self.fail_bad_base = fail_bad_base

    def run(self, ctx):
        data = ctx.run.input or {}
        if self.fail_base_all and ctx.run.agent_version == "1.0.0":
            raise RunnerPermanentError("base failed", code="base_error")
        if self.fail_candidate_all and ctx.run.agent_version == "2.0.0":
            raise RunnerPermanentError("candidate failed", code="candidate_error")
        if (
            self.fail_bad_base
            and ctx.run.agent_version == "1.0.0"
            and data.get("bad")
        ):
            raise RunnerPermanentError("bad base failed", code="bad_base")
        return {"ok": True, "message": data.get("message", "")}


class InlineRunQueue:
    """Executes the queued run synchronously with the real Worker (no RQ)."""

    def __init__(self, repo, clock, settings, runner=None) -> None:
        self.clock = clock
        self.enqueued: list[str] = []
        self.worker = Worker(
            repo, clock, settings, runner=runner or ScriptedRunner()
        )

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append(run_id)
        for _ in range(10):
            outcome = self.worker.process_run(run_id)
            if outcome.outcome != "retry_scheduled":
                return
            self.clock.sleep(outcome.retry_delay or 0.0)


class ConfiguredRunner:
    """Deterministic runner with per-version latency, outcomes and failures."""

    def __init__(
        self,
        *,
        delays: dict[str, float] | None = None,
        outcomes: dict[tuple[str, str], str] | None = None,
        fail: set[tuple[str, str]] | None = None,
    ) -> None:
        self.delays = delays or {}
        self.outcomes = outcomes or {}
        self.fail = fail or set()

    def run(self, ctx):
        version = ctx.run.agent_version
        message = (ctx.run.input or {}).get("message", "")
        delay = self.delays.get(version)
        if delay:
            ctx.clock.advance(delay)
        if (version, message) in self.fail:
            raise RunnerPermanentError(
                f"{version} failed on {message}", code="scripted_failure"
            )
        outcome = self.outcomes.get((version, message))
        if outcome is not None:
            return {"outcome": outcome}
        return {"ok": True, "message": message}


class ModelCallInlineRunQueue(InlineRunQueue):
    """Inline run queue that records deterministic model calls per version."""

    def __init__(self, repo, clock, settings, runner, calls_by_version) -> None:
        super().__init__(repo, clock, settings, runner=runner)
        self.repo = repo
        self.calls_by_version = calls_by_version

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append(run_id)
        run = self.repo.get_run(run_id)
        for _ in range(10):
            outcome = self.worker.process_run(run_id)
            if outcome.outcome != "retry_scheduled":
                break
            self.clock.sleep(outcome.retry_delay or 0.0)
        stored = self.repo.get_run(run_id)
        spec = self.calls_by_version.get(run.agent_version)
        if spec is None or stored is None:
            return
        from decimal import Decimal

        from agent_platform.model.contracts import ModelCall

        for call in spec:
            self.repo.record_model_call(
                ModelCall(
                    id=str(uuid.uuid4()),
                    run_id=run_id,
                    attempt_token=stored.attempt_token
                    or "00000000-0000-0000-0000-000000000000",
                    provider="test",
                    model="gpt-x",
                    pricing_version="v1",
                    prompt_tokens=call.get("tokens_in"),
                    completion_tokens=call.get("tokens_out"),
                    cost_usd=(
                        Decimal(call["cost_usd"])
                        if call.get("cost_usd") is not None
                        else None
                    ),
                    tokens_unknown=bool(call.get("tokens_unknown", False)),
                    outcome=str(stored.status),
                    created_at=self.clock.now(),
                )
            )


def _settings(**overrides) -> Settings:
    base = {
        "api_default_page_size": 20,
        "api_max_page_size": 100,
        "run_default_timeout_seconds": 30,
        "run_default_max_attempts": 3,
        "run_retry_base_seconds": 1.0,
        "run_retry_cap_seconds": 60.0,
        "run_stale_after_seconds": 60,
        "run_input_max_bytes": 16_384,
        "worker_id": "test-worker",
        "diff_poll_interval_seconds": 0.25,
        "diff_default_wait_timeout_seconds": 600,
    }
    base.update(overrides)
    return Settings(**base)


def _setup(repo=None, *, items=None, settings=None):
    settings = settings or _settings()
    repo = repo if repo is not None else InMemoryRepository()
    clock = FakeClock()
    versions = VersionService(repo, clock)
    base = versions.create_version(
        agent_name="rag-banking",
        version="1.0.0",
        model="gpt-x",
        prompt_ref=PROMPT_REF,
        tools=[],
        settings={"retrieval_k": 5},
    )
    candidate = versions.create_version(
        agent_name="rag-banking",
        version="2.0.0",
        model="gpt-x",
        prompt_ref=PROMPT_REF,
        tools=[],
        settings={"retrieval_k": 7},
    )
    fixture_service = FixtureSetService(repo, clock, settings)
    fixture_set = fixture_service.create_fixture_set(
        name="smoke",
        items=items
        or [
            {"name": "q-001", "payload": {"message": "one"}},
            {"name": "q-002", "payload": {"message": "two"}},
            {"name": "q-003", "payload": {"message": "three"}},
        ],
    )
    return repo, clock, settings, base, candidate, fixture_set


def _fixtures_by_id(repo, fixture_set):
    fixtures, _ = repo.list_fixtures(fixture_set.id, limit=100, offset=0)
    return {fixture.id: fixture for fixture in fixtures}


def test_diff_service_create_validates_settings_and_enqueues_queued_job():
    repo, clock, settings, base, candidate, fixture_set = _setup()
    queue = RecordingQueue()
    service = DiffService(repo, clock, settings, queue)

    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"concurrency": 2, "timeout_seconds": 12},
    )
    assert uuid.UUID(job.id)
    assert job.status == "queued"
    assert job.base_version_id == base.id
    assert job.candidate_version_id == candidate.id
    assert job.fixture_set_id == fixture_set.id
    assert job.settings == {
        "concurrency": 2,
        "timeout_seconds": 12,
        "max_attempts": settings.run_default_max_attempts,
        "wait_timeout_seconds": settings.diff_default_wait_timeout_seconds,
    }
    assert job.summary is None and job.provenance is None
    assert job.error_code is None and job.started_at is None and job.finished_at is None
    assert job.created_at == clock.now()
    assert queue.enqueued_diffs == [job.id]
    assert repo.get_diff_job(job.id) == job
    assert service.get_diff(job.id) == job
    assert service.list_diffs() == [job]
    assert service.list_diffs(status="queued") == [job]

    defaults = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={},
    )
    assert defaults.settings == {
        "concurrency": 4,
        "timeout_seconds": settings.run_default_timeout_seconds,
        "max_attempts": settings.run_default_max_attempts,
        "wait_timeout_seconds": settings.diff_default_wait_timeout_seconds,
    }

    for version_id in (str(uuid.uuid4()), "not-a-uuid"):
        with pytest.raises(AgentVersionNotFound):
            service.create_diff(
                base_version_id=version_id,
                candidate_version_id=candidate.id,
                fixture_set_id=fixture_set.id,
            )
        with pytest.raises(AgentVersionNotFound):
            service.create_diff(
                base_version_id=base.id,
                candidate_version_id=version_id,
                fixture_set_id=fixture_set.id,
            )
    for fixture_id in (str(uuid.uuid4()), "not-a-uuid"):
        with pytest.raises(FixtureSetNotFound):
            service.create_diff(
                base_version_id=base.id,
                candidate_version_id=candidate.id,
                fixture_set_id=fixture_id,
            )

    bad_settings = [
        "not-a-dict",
        {"unknown": 1},
        {"concurrency": 0},
        {"concurrency": 33},
        {"concurrency": True},
        {"concurrency": "2"},
        {"timeout_seconds": 0},
        {"timeout_seconds": 3601},
        {"max_attempts": 0},
        {"max_attempts": 11},
        {"wait_timeout_seconds": 0},
        {"wait_timeout_seconds": 7201},
    ]
    for bad in bad_settings:
        with pytest.raises(InvalidRequest):
            service.create_diff(
                base_version_id=base.id,
                candidate_version_id=candidate.id,
                fixture_set_id=fixture_set.id,
                settings=bad,
            )

    with pytest.raises(DiffNotFound) as exc:
        service.get_diff(str(uuid.uuid4()))
    assert exc.value.code == "diff_not_found"
    with pytest.raises(DiffNotFound):
        service.get_diff("not-a-uuid")
    with pytest.raises(InvalidRequest):
        service.list_diffs(status="bogus")


def test_diff_service_queue_failure_keeps_queued_job_for_recovery():
    repo, clock, settings, base, candidate, fixture_set = _setup()
    service = DiffService(repo, clock, settings, FailingDiffQueue())
    with pytest.raises(QueueUnavailable):
        service.create_diff(
            base_version_id=base.id,
            candidate_version_id=candidate.id,
            fixture_set_id=fixture_set.id,
        )
    jobs = repo.list_diff_jobs()
    assert len(jobs) == 1 and jobs[0].status == "queued"


def test_diff_worker_runs_controlled_sets_and_is_queued_to_succeeded():
    repo, clock, settings, base, candidate, fixture_set = _setup()
    diff_queue = RecordingQueue()
    service = DiffService(repo, clock, settings, diff_queue)
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"concurrency": 2, "timeout_seconds": 9, "max_attempts": 2},
    )
    run_queue = InlineRunQueue(repo, clock, settings)
    worker = DiffWorker(repo, clock, settings, run_queue)
    assert worker.process_diff(job.id) == "succeeded"

    done = service.get_diff(job.id)
    assert done.status == "succeeded"
    assert done.error_code is None
    assert done.started_at is not None and done.finished_at is not None
    assert done.started_at <= done.finished_at
    assert done.summary == {
        "n_fixtures": 3,
        "compared": 3,
        "excluded": 0,
        "outcome_changed": 0,
        "new_failure": 0,
        "fixed_failure": 0,
        "latency_regression": 0,
        "cost_delta_sum": None,
        "tokens_in_sum": None,
        "tokens_out_sum": None,
        "unknown_cost_n": 3,
        "unknown_tokens_n": 3,
        "answered_base": 3,
        "answered_candidate": 3,
        "base_succeeded": 3,
        "candidate_succeeded": 3,
        "deadline_reached": False,
    }
    assert done.provenance is not None
    assert done.provenance["config_hashes"] == {
        "base": base.config_hash,
        "candidate": candidate.config_hash,
    }
    assert done.provenance["fixture_hash"] == fixture_set.hash
    assert done.provenance["concurrency"] == 2
    assert done.provenance["concurrency_base"] == 2
    assert done.provenance["concurrency_candidate"] == 2
    assert done.provenance["uncontrolled"] is False
    assert done.provenance["latency_threshold"] == {
        "min_ms": 50,
        "relative_percent": 20,
    }
    assert done.provenance["timeout_seconds"] == 9
    assert done.provenance["max_attempts"] == 2
    assert done.provenance["wait_timeout_seconds"] == 600
    assert done.provenance["environment"] == {"runner": settings.runner}

    items = repo.list_diff_items(job.id)
    assert len(items) == 3
    assert len(run_queue.enqueued) == 6
    all_runs = [repo.get_run(run_id) for run_id in run_queue.enqueued]
    assert all(run is not None and run.status == RunStatus.SUCCEEDED for run in all_runs)
    assert {run.trigger_type for run in all_runs} == {"diff"}
    assert {run.timeout_seconds for run in all_runs} == {9}
    assert {run.max_attempts for run in all_runs} == {2}
    assert {run.agent_version_id for run in all_runs} == {base.id, candidate.id}
    base_runs = [run for run in all_runs if run.agent_version_id == base.id]
    candidate_runs = [run for run in all_runs if run.agent_version_id == candidate.id]
    assert len(base_runs) == 3 and len(candidate_runs) == 3
    assert {run.agent_version for run in base_runs} == {"1.0.0"}
    assert {run.agent_version for run in candidate_runs} == {"2.0.0"}

    fixtures = _fixtures_by_id(repo, fixture_set)
    for item in items:
        base_run = repo.get_run(item.base_run_id)
        candidate_run = repo.get_run(item.candidate_run_id)
        expected_input = fixtures[item.fixture_id].payload
        assert base_run.input == expected_input
        assert candidate_run.input == expected_input
        assert item.outcome_base == "answered" and item.outcome_candidate == "answered"
        assert item.latency_base_ms == 0 and item.latency_candidate_ms == 0
        assert item.cost_base is None and item.cost_candidate is None
        assert item.tokens_base is None and item.tokens_candidate is None
        assert item.flags == []
        assert item.explanation_codes == ["cost_unknown", "tokens_unknown"]
        assert item.excluded_side is None and item.exclusion_reason is None

    # Duplicate RQ delivery after success is skipped without new rows.
    assert worker.process_diff(job.id) == "skipped"
    assert len(repo.list_diff_items(job.id)) == 3
    assert len(run_queue.enqueued) == 6


def test_diff_worker_base_all_fail_marks_failed_and_keeps_links():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[
            {"name": "q-001", "payload": {"message": "one"}},
            {"name": "q-002", "payload": {"message": "two"}},
        ]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"max_attempts": 1},
    )
    run_queue = InlineRunQueue(
        repo, clock, settings, runner=ScriptedRunner(fail_base_all=True)
    )
    assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "failed"
    done = service.get_diff(job.id)
    assert done.status == "failed"
    assert done.error_code == "base_run_failures"
    assert done.finished_at is not None
    assert done.summary["base_succeeded"] == 0
    assert done.summary["candidate_succeeded"] == 2
    items = repo.list_diff_items(job.id)
    assert len(items) == 2
    base_runs = [repo.get_run(item.base_run_id) for item in items]
    candidate_runs = [repo.get_run(item.candidate_run_id) for item in items]
    assert all(run.status == RunStatus.FAILED for run in base_runs)
    assert all(run.status == RunStatus.SUCCEEDED for run in candidate_runs)


def test_diff_worker_candidate_all_fail_marks_failed():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[{"name": "q-001", "payload": {"message": "one"}}]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"max_attempts": 1},
    )
    run_queue = InlineRunQueue(
        repo, clock, settings, runner=ScriptedRunner(fail_candidate_all=True)
    )
    assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "failed"
    done = service.get_diff(job.id)
    assert done.status == "failed"
    assert done.error_code == "candidate_run_failures"
    assert done.summary["base_succeeded"] == 1
    assert done.summary["candidate_succeeded"] == 0


def test_diff_worker_partial_base_failure_succeeds_with_failed_link_retained():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[
            {"name": "q-001", "payload": {"message": "good"}},
            {"name": "q-002", "payload": {"message": "bad", "bad": True}},
        ]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"max_attempts": 1},
    )
    run_queue = InlineRunQueue(
        repo, clock, settings, runner=ScriptedRunner(fail_bad_base=True)
    )
    assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "succeeded"
    done = service.get_diff(job.id)
    assert done.status == "succeeded"
    assert done.error_code is None
    assert done.summary["base_succeeded"] == 1
    assert done.summary["candidate_succeeded"] == 2
    fixtures = _fixtures_by_id(repo, fixture_set)
    items = {
        fixtures[item.fixture_id].name: item for item in repo.list_diff_items(job.id)
    }
    assert repo.get_run(items["q-001"].base_run_id).status == RunStatus.SUCCEEDED
    assert repo.get_run(items["q-002"].base_run_id).status == RunStatus.FAILED
    assert repo.get_run(items["q-002"].candidate_run_id).status == RunStatus.SUCCEEDED


def test_diff_worker_wait_bound_cancels_pending_runs_and_keeps_exclusions():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[
            {"name": "q-001", "payload": {"message": "one"}},
            {"name": "q-002", "payload": {"message": "two"}},
        ]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"concurrency": 2, "wait_timeout_seconds": 1},
    )
    run_queue = RecordingQueue()
    assert DiffWorker(
        repo, clock, settings, run_queue
    ).process_diff(job.id) == "failed"
    done = service.get_diff(job.id)
    assert done.status == "failed"
    assert done.error_code == "base_run_failures"
    assert done.finished_at == clock.now()
    assert done.summary == {
        "n_fixtures": 2,
        "compared": 0,
        "excluded": 2,
        "outcome_changed": 0,
        "new_failure": 0,
        "fixed_failure": 0,
        "latency_regression": 0,
        "cost_delta_sum": "0.000000",
        "tokens_in_sum": 0,
        "tokens_out_sum": 0,
        "unknown_cost_n": 0,
        "unknown_tokens_n": 0,
        "answered_base": 0,
        "answered_candidate": 0,
        "base_succeeded": 0,
        "candidate_succeeded": 0,
        "deadline_reached": True,
    }
    assert len(run_queue.enqueued) == 4
    items = repo.list_diff_items(job.id)
    assert len(items) == 2
    for item in items:
        assert item.excluded_side == "both"
        assert item.exclusion_reason == "base_timeout+candidate_timeout"
        assert repo.get_run(item.base_run_id).status == RunStatus.CANCELLED
        assert repo.get_run(item.candidate_run_id).status == RunStatus.CANCELLED


def test_diff_worker_queue_failure_and_missing_references_fail_readably():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[{"name": "q-001", "payload": {"message": "one"}}]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
    )
    assert DiffWorker(
        repo, clock, settings, FailingRunQueue()
    ).process_diff(job.id) == "failed"
    done = service.get_diff(job.id)
    assert done.status == "failed"
    assert done.error_code == "queue_unavailable"
    assert repo.list_diff_items(job.id) == []

    # Missing fixture or version rows after enqueue still end in a failed job.
    job2 = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
    )
    repo._fixture_sets.pop(fixture_set.id)
    assert DiffWorker(
        repo, clock, settings, RecordingQueue()
    ).process_diff(job2.id) == "failed"
    assert service.get_diff(job2.id).error_code == "fixture_set_not_found"

    # A job already claimed by another worker is skipped, not mutated.
    repo._fixture_sets[fixture_set.id] = fixture_set
    job3 = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
    )
    assert service.mark_running(job3.id) is not None
    assert DiffWorker(
        repo, clock, settings, RecordingQueue()
    ).process_diff(job3.id) == "skipped"
    assert service.get_diff(job3.id).status == "running"

    job4 = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
    )
    repo._agent_versions.pop(base.id)
    assert DiffWorker(
        repo, clock, settings, RecordingQueue()
    ).process_diff(job4.id) == "failed"
    assert service.get_diff(job4.id).error_code == "base_version_not_found"
    assert DiffWorker(
        repo, clock, settings, RecordingQueue()
    ).process_diff(str(uuid.uuid4())) == "not_found"


def _items_by_name(repo, fixture_set, job):
    fixtures = _fixtures_by_id(repo, fixture_set)
    return {
        fixtures[item.fixture_id].name: item
        for item in repo.list_diff_items(job.id)
    }


def test_diff_worker_paired_comparison_flags_costs_and_tokens():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[
            {"name": "q-001", "payload": {"message": "one"}},
            {"name": "q-002", "payload": {"message": "two"}},
        ]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"concurrency": 1, "max_attempts": 1},
    )
    runner = ConfiguredRunner(
        delays={"1.0.0": 0.1, "2.0.0": 0.1},
        outcomes={("2.0.0", "one"): "refused"},
        fail={("2.0.0", "two")},
    )
    run_queue = ModelCallInlineRunQueue(
        repo,
        clock,
        settings,
        runner,
        {
            "1.0.0": [{"tokens_in": 100, "tokens_out": 20, "cost_usd": "0.10"}],
            "2.0.0": [{"tokens_in": 80, "tokens_out": 10, "cost_usd": "0.08"}],
        },
    )
    assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "succeeded"
    done = service.get_diff(job.id)
    assert done.summary == {
        "n_fixtures": 2,
        "compared": 2,
        "excluded": 0,
        "outcome_changed": 2,
        "new_failure": 1,
        "fixed_failure": 0,
        "latency_regression": 0,
        "cost_delta_sum": "-0.040000",
        "tokens_in_sum": -40,
        "tokens_out_sum": -20,
        "unknown_cost_n": 0,
        "unknown_tokens_n": 0,
        "answered_base": 2,
        "answered_candidate": 0,
        "base_succeeded": 2,
        "candidate_succeeded": 1,
        "deadline_reached": False,
    }
    from decimal import Decimal

    items = _items_by_name(repo, fixture_set, job)
    first = items["q-001"]
    assert first.outcome_base == "answered" and first.outcome_candidate == "refused"
    assert first.latency_base_ms == 100 and first.latency_candidate_ms == 100
    assert first.cost_base == Decimal("0.10")
    assert first.cost_candidate == Decimal("0.08")
    assert first.tokens_base == {"tokens_in": 100, "tokens_out": 20}
    assert first.tokens_candidate == {"tokens_in": 80, "tokens_out": 10}
    assert first.flags == ["outcome_changed"]
    assert first.explanation_codes == ["outcome_changed"]
    second = items["q-002"]
    assert second.outcome_base == "answered" and second.outcome_candidate == "failed"
    assert second.flags == ["outcome_changed", "new_failure"]
    assert second.explanation_codes == ["outcome_changed", "new_failure"]


def test_diff_worker_latency_regression_uses_threshold_and_records_provenance():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[{"name": "q-001", "payload": {"message": "one"}}]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"concurrency": 2},
    )
    runner = ConfiguredRunner(delays={"1.0.0": 0.1, "2.0.0": 0.6})
    run_queue = InlineRunQueue(repo, clock, settings, runner=runner)
    assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "succeeded"
    done = service.get_diff(job.id)
    assert done.provenance["concurrency"] == 2
    assert done.provenance["concurrency_base"] == 2
    assert done.provenance["concurrency_candidate"] == 2
    assert done.provenance["uncontrolled"] is False
    assert done.summary["latency_regression"] == 1
    assert done.summary["compared"] == 1 and done.summary["excluded"] == 0
    item = repo.list_diff_items(job.id)[0]
    assert item.latency_base_ms == 100 and item.latency_candidate_ms == 600
    assert item.flags == ["latency_regression"]
    assert item.explanation_codes == [
        "latency_regression",
        "cost_unknown",
        "tokens_unknown",
    ]


def test_diff_worker_unknown_cost_and_tokens_stay_null_never_zero():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[{"name": "q-001", "payload": {"message": "one"}}]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
    )
    runner = ConfiguredRunner(delays={"1.0.0": 0.1, "2.0.0": 0.1})
    run_queue = ModelCallInlineRunQueue(
        repo,
        clock,
        settings,
        runner,
        {
            "1.0.0": [
                {
                    "tokens_in": None,
                    "tokens_out": None,
                    "cost_usd": None,
                    "tokens_unknown": True,
                }
            ],
            "2.0.0": [{"tokens_in": 10, "tokens_out": 5, "cost_usd": "0.02"}],
        },
    )
    assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "succeeded"
    done = service.get_diff(job.id)
    assert done.summary["unknown_cost_n"] == 1
    assert done.summary["unknown_tokens_n"] == 1
    assert done.summary["cost_delta_sum"] is None
    assert done.summary["tokens_in_sum"] is None
    assert done.summary["tokens_out_sum"] is None
    assert done.summary["cost_delta_sum"] != "0.000000"
    assert done.summary["answered_base"] == 1
    assert done.summary["answered_candidate"] == 1
    item = repo.list_diff_items(job.id)[0]
    assert item.outcome_base == "answered" and item.outcome_candidate == "answered"
    assert item.cost_base is None and item.tokens_base is None
    from decimal import Decimal

    assert item.cost_candidate == Decimal("0.02")
    assert item.tokens_candidate == {"tokens_in": 10, "tokens_out": 5}
    assert item.flags == []
    assert item.explanation_codes == ["cost_unknown", "tokens_unknown"]
    assert item.excluded_side is None


def test_diff_worker_cheaper_but_worse_is_flagged_new_failure():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[
            {"name": "q-001", "payload": {"message": "one"}},
            {"name": "q-002", "payload": {"message": "two"}},
            {"name": "q-003", "payload": {"message": "three"}},
        ]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
        settings={"max_attempts": 1},
    )
    runner = ConfiguredRunner(
        delays={"1.0.0": 0.1, "2.0.0": 0.1},
        fail={("2.0.0", "two"), ("2.0.0", "three")},
    )
    run_queue = ModelCallInlineRunQueue(
        repo,
        clock,
        settings,
        runner,
        {
            "1.0.0": [{"tokens_in": 100, "tokens_out": 20, "cost_usd": "0.10"}],
            "2.0.0": [{"tokens_in": 10, "tokens_out": 2, "cost_usd": "0.01"}],
        },
    )
    assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "succeeded"
    done = service.get_diff(job.id)
    assert done.status == "succeeded"
    assert done.summary["compared"] == 3 and done.summary["excluded"] == 0
    assert done.summary["answered_base"] == 3
    assert done.summary["answered_candidate"] == 1
    assert done.summary["new_failure"] == 2
    assert done.summary["outcome_changed"] == 2
    assert done.summary["fixed_failure"] == 0
    assert done.summary["cost_delta_sum"] == "-0.270000"
    assert done.summary["unknown_cost_n"] == 0
    items = _items_by_name(repo, fixture_set, job)
    assert items["q-001"].flags == []
    assert items["q-002"].flags == ["outcome_changed", "new_failure"]
    assert items["q-003"].flags == ["outcome_changed", "new_failure"]


def test_diff_worker_invalid_outcome_is_an_explicit_exclusion():
    repo, clock, settings, base, candidate, fixture_set = _setup(
        items=[
            {"name": "q-001", "payload": {"message": "one"}},
            {"name": "q-002", "payload": {"message": "two"}},
        ]
    )
    service = DiffService(repo, clock, settings, RecordingQueue())
    job = service.create_diff(
        base_version_id=base.id,
        candidate_version_id=candidate.id,
        fixture_set_id=fixture_set.id,
    )
    runner = ConfiguredRunner(
        delays={"1.0.0": 0.1, "2.0.0": 0.1},
        outcomes={("2.0.0", "two"): "bogus"},
    )
    run_queue = InlineRunQueue(repo, clock, settings, runner=runner)
    assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "succeeded"
    done = service.get_diff(job.id)
    assert done.summary["n_fixtures"] == 2
    assert done.summary["compared"] == 1
    assert done.summary["excluded"] == 1
    assert done.summary["compared"] + done.summary["excluded"] == 2
    assert done.summary["unknown_cost_n"] == 1
    assert done.summary["answered_base"] == 1
    assert done.summary["answered_candidate"] == 1
    items = _items_by_name(repo, fixture_set, job)
    normal = items["q-001"]
    assert normal.outcome_base == "answered" and normal.outcome_candidate == "answered"
    assert normal.flags == []
    excluded = items["q-002"]
    assert excluded.outcome_base == "answered"
    assert excluded.outcome_candidate == "unknown"
    assert excluded.excluded_side == "candidate"
    assert excluded.exclusion_reason == "invalid_outcome"
    assert excluded.flags == [] and excluded.explanation_codes == []
