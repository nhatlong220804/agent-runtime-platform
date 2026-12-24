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
        "excluded": 0,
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
        assert item.flags == [] and item.explanation_codes == []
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
        "excluded": 2,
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
