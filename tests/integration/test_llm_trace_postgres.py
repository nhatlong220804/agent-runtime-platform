from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine

from agent_platform.config import Settings
from agent_platform.db.repository import SqlRepository, make_session_factory
from agent_platform.domain.clock import SystemClock
from agent_platform.service.runs import RunService

pytestmark = pytest.mark.integration


def _database_url() -> str:
    return os.environ.get("DATABASE_URL") or Settings.from_env().database_url


def test_trace_events_are_appended_with_contiguous_seq_on_postgres():
    engine = create_engine(_database_url(), pool_pre_ping=True, future=True)
    try:
        repo = SqlRepository(make_session_factory(engine))
        clock = SystemClock()
        settings = Settings(database_url=_database_url(), redis_url="redis://unused")
        service = RunService(repo, clock, settings)
        run = service.create_run(
            agent_name="agent-demo",
            agent_version="m7",
            input={"prompt": "trace append check"},
            idempotency_key=f"it-trace-append-{uuid.uuid4()}",
            timeout_seconds=30,
            max_attempts=1,
        ).run
        before, _ = repo.list_events(run.id, limit=100)
        assert service.record_trace_event(
            run.id, "agent.model_call", details={"step": 1, "model": "gpt-6.2-sol"}
        )
        assert service.record_trace_event(
            run.id, "agent.answer", details={"step": 2, "answer_preview": "ok"}
        )
        assert repo.list_events("00000000-0000-4000-8000-000000000000", limit=10)[0] == []
        after, _ = repo.list_events(run.id, limit=100)
        assert len(after) == len(before) + 2
        seqs = [event.seq for event in after]
        assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
        assert seqs[-2:] == [seqs[-1] - 1, seqs[-1]]
        assert after[-2].type == "agent.model_call"
        assert after[-2].details == {"step": 1, "model": "gpt-6.2-sol"}
        assert after[-1].type == "agent.answer"
        stored = repo.get_run(run.id)
        assert stored is not None and stored.status.value == "queued"
    finally:
        engine.dispose()
