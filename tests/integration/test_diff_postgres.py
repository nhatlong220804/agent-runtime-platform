"""M5-T04 integration tests: diff job persistence, atomic transitions and worker on PostgreSQL."""

from __future__ import annotations

import os
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository
from agent_platform.diff.service import DiffService, derive_exclusions
from agent_platform.diff.worker import DiffWorker
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.models import RunStatus
from agent_platform.fixtures.service import FixtureSetService
from agent_platform.versions.service import VersionService
from agent_platform.worker.worker import Worker

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]
PROMPT_REF = "sha256:" + "b" * 64


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


def _truncate(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE diff_items, diff_jobs, fixtures, fixture_sets, "
                "agent_versions, agents, run_events, runs "
                "RESTART IDENTITY CASCADE"
            )
        )


class _RecordingQueue:
    def __init__(self) -> None:
        self.enqueued_diffs: list[str] = []
        self.enqueued: list[str] = []

    def enqueue_diff(self, diff_id: str) -> None:
        self.enqueued_diffs.append(diff_id)

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append(run_id)


class _InlineRunQueue:
    def __init__(self, repo, clock, settings) -> None:
        self.worker = Worker(repo, clock, settings)
        self.enqueued: list[str] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append(run_id)
        self.worker.process_run(run_id)


def _seed(repo, clock, settings, *, item_payloads=None):
    versions = VersionService(repo, clock)
    base = versions.create_version(
        agent_name="rag-banking",
        version="1.0.0",
        model="gpt-x",
        prompt_ref=PROMPT_REF,
        tools=[],
        settings={},
    )
    candidate = versions.create_version(
        agent_name="rag-banking",
        version="2.0.0",
        model="gpt-x",
        prompt_ref=PROMPT_REF,
        tools=[],
        settings={},
    )
    fixtures = FixtureSetService(repo, clock, settings).create_fixture_set(
        name="pg-smoke",
        items=item_payloads
        or [
            {"name": "q-001", "payload": {"message": "one"}},
            {"name": "q-002", "payload": {"message": "two"}},
        ],
    )
    return base, candidate, fixtures


def test_diff_worker_persists_status_run_links_and_items_on_postgres():
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        repo = SqlRepository(Session)
        clock = FakeClock()
        settings = Settings.from_env()
        base, candidate, fixture_set = _seed(repo, clock, settings)
        diff_queue = _RecordingQueue()
        service = DiffService(repo, clock, settings, diff_queue)
        job = service.create_diff(
            base_version_id=base.id,
            candidate_version_id=candidate.id,
            fixture_set_id=fixture_set.id,
            settings={"concurrency": 2, "timeout_seconds": 7, "max_attempts": 1},
        )
        assert repo.get_diff_job(job.id) == job
        assert diff_queue.enqueued_diffs == [job.id]
        assert [row.id for row in repo.list_diff_jobs(status="queued")] == [job.id]
        assert repo.list_diff_jobs(status="running") == []
        assert repo.list_diff_jobs(status="succeeded") == []
        assert repo.list_diff_jobs(status="failed") == []

        run_queue = _InlineRunQueue(repo, clock, settings)
        worker = DiffWorker(repo, clock, settings, run_queue)
        assert worker.process_diff(job.id) == "succeeded"
        done = service.get_diff(job.id)
        assert done.started_at is not None and done.finished_at is not None
        assert done.summary["base_succeeded"] == 2
        assert done.summary["candidate_succeeded"] == 2
        assert done.summary["n_fixtures"] == 2
        assert done.summary["compared"] == 2 and done.summary["excluded"] == 0
        assert done.summary["outcome_changed"] == 0
        assert done.summary["new_failure"] == 0
        assert done.summary["fixed_failure"] == 0
        assert done.summary["latency_regression"] == 0
        assert done.summary["unknown_cost_n"] == 2
        assert done.summary["unknown_tokens_n"] == 2
        assert done.summary["cost_delta_sum"] is None
        assert done.summary["tokens_in_sum"] is None
        assert done.summary["tokens_out_sum"] is None
        assert done.summary["answered_base"] == 2
        assert done.summary["answered_candidate"] == 2
        assert done.provenance["concurrency_base"] == 2
        assert done.provenance["concurrency_candidate"] == 2
        assert done.provenance["uncontrolled"] is False
        assert repo.list_diff_jobs(status="succeeded")[0].id == job.id
        assert repo.list_diff_jobs(status="running") == []

        items = repo.list_diff_items(job.id)
        assert len(items) == 2
        assert len(run_queue.enqueued) == 4
        fixtures, _ = repo.list_fixtures(fixture_set.id, limit=10, offset=0)
        fixture_names = {fixture.id: fixture.name for fixture in fixtures}
        assert [fixture_names[item.fixture_id] for item in items] == ["q-001", "q-002"]
        for item in items:
            base_run = repo.get_run(item.base_run_id)
            candidate_run = repo.get_run(item.candidate_run_id)
            assert base_run.status == RunStatus.SUCCEEDED
            assert candidate_run.status == RunStatus.SUCCEEDED
            assert base_run.agent_version_id == base.id
            assert candidate_run.agent_version_id == candidate.id
            assert base_run.trigger_type == "diff"
            assert base_run.timeout_seconds == 7
            assert base_run.max_attempts == 1
            assert item.outcome_base == "answered"
            assert item.outcome_candidate == "answered"
            assert item.latency_base_ms == 0 and item.latency_candidate_ms == 0
            assert item.cost_base is None and item.cost_candidate is None
            assert item.tokens_base is None and item.tokens_candidate is None
            assert item.flags == []
            assert item.explanation_codes == ["cost_unknown", "tokens_unknown"]

        with engine.begin() as conn:
            linked = conn.execute(
                text(
                    "SELECT count(*) FROM runs WHERE trigger_type = 'diff' "
                    "AND agent_version_id IS NOT NULL"
                )
            ).scalar_one()
        assert linked == 4

        # Duplicate delivery after success is skipped; rows stay untouched.
        assert worker.process_diff(job.id) == "skipped"
        assert len(run_queue.enqueued) == 4
        assert len(repo.list_diff_items(job.id)) == 2
    finally:
        _truncate(engine)
        engine.dispose()


def test_diff_transition_is_atomic_and_guards_state_on_postgres():
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        repo = SqlRepository(Session)
        clock = FakeClock()
        settings = Settings.from_env()
        base, candidate, fixture_set = _seed(repo, clock, settings)
        service = DiffService(repo, clock, settings, _RecordingQueue())

        job = service.create_diff(
            base_version_id=base.id,
            candidate_version_id=candidate.id,
            fixture_set_id=fixture_set.id,
        )
        now = datetime(2026, 1, 1, 9, 0, 0, tzinfo=UTC)
        assert repo.transition_diff_job(
            job.id,
            expected_status="running",
            to_status="succeeded",
            changes={"finished_at": now},
        ) is None

        barrier = threading.Barrier(2)
        results: list[object] = []
        lock = threading.Lock()

        def claim() -> None:
            barrier.wait()
            claimed = repo.transition_diff_job(
                job.id,
                expected_status="queued",
                to_status="running",
                changes={"started_at": now},
            )
            with lock:
                results.append(claimed)

        threads = [threading.Thread(target=claim) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        winners = [result for result in results if result is not None]
        assert len(winners) == 1
        assert winners[0].status == "running"
        assert winners[0].started_at == now
        assert repo.transition_diff_job(
            job.id,
            expected_status="queued",
            to_status="running",
            changes={"started_at": now},
        ) is None

        finished = repo.transition_diff_job(
            job.id,
            expected_status="running",
            to_status="failed",
            changes={"finished_at": now, "error_code": "base_run_failures"},
        )
        assert finished is not None
        assert finished.status == "failed"
        assert finished.error_code == "base_run_failures"
        assert finished.finished_at == now
        assert repo.transition_diff_job(
            job.id,
            expected_status="running",
            to_status="succeeded",
            changes={"finished_at": now},
        ) is None
        assert repo.get_diff_job(str(uuid.uuid4())) is None
    finally:
        _truncate(engine)
        engine.dispose()


def test_diff_exclusions_persist_and_are_readable_on_postgres():
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        _truncate(engine)
        Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)
        repo = SqlRepository(Session)
        clock = FakeClock()
        settings = Settings.from_env()
        base, candidate, fixture_set = _seed(
            repo,
            clock,
            settings,
            item_payloads=[{"name": "q-001", "payload": {"message": "one"}}],
        )
        service = DiffService(repo, clock, settings, _RecordingQueue())
        job = service.create_diff(
            base_version_id=base.id,
            candidate_version_id=candidate.id,
            fixture_set_id=fixture_set.id,
            settings={"wait_timeout_seconds": 1},
        )
        run_queue = _RecordingQueue()
        assert DiffWorker(repo, clock, settings, run_queue).process_diff(job.id) == "failed"
        done = service.get_diff(job.id)
        assert done.status == "failed"
        assert done.error_code == "base_run_failures"
        assert done.summary["excluded"] == 1
        assert done.summary["compared"] == 0
        assert done.provenance["uncontrolled"] is False

        items, total, effective_limit, effective_offset = service.page_items(
            job.id, limit=10, offset=0
        )
        assert total == 1 and effective_limit == 10 and effective_offset == 0
        assert len(items) == 1
        assert items[0].excluded_side == "both"
        assert items[0].exclusion_reason == "base_timeout+candidate_timeout"
        exclusions = derive_exclusions(items)
        assert len(exclusions) == 1
        assert exclusions[0].fixture_id == items[0].fixture_id
        assert exclusions[0].side == "both"
        assert exclusions[0].reason == "base_timeout+candidate_timeout"

        by_id = service.get_item(job.id, items[0].fixture_id)
        by_name = service.get_item(job.id, "q-001")
        assert by_id == items[0] and by_name == items[0]
        names = service.fixture_names(done)
        assert names[items[0].fixture_id] == "q-001"
        # A second service instance reads the persisted exclusion from PostgreSQL.
        service2 = DiffService(repo, clock, settings, _RecordingQueue())
        again = service2.page_items(job.id, flag="outcome_changed")[0]
        assert again == []
        assert service2.get_item(job.id, "q-001").exclusion_reason == (
            "base_timeout+candidate_timeout"
        )
    finally:
        _truncate(engine)
        engine.dispose()
