from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from agent_platform.api.app import create_app  # noqa: E402
from agent_platform.config import Settings  # noqa: E402
from agent_platform.db.memory import InMemoryRepository  # noqa: E402
from agent_platform.domain.clock import FakeClock  # noqa: E402
from agent_platform.domain.errors import QueueUnavailable  # noqa: E402
from agent_platform.service.runs import RunService  # noqa: E402


class FakeQueue:
    """Records enqueue calls. `fail_next` simulates a post-commit dispatch failure."""

    def __init__(self) -> None:
        self.enqueued: list[tuple[str, float]] = []
        self.enqueued_diffs: list[str] = []
        self.resume_jobs: list[tuple[str, str]] = []
        self.healthy = True
        self.fail_next = False

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        if self.fail_next:
            self.fail_next = False
            raise QueueUnavailable("queue unavailable (fake)")
        if not self.healthy:
            raise QueueUnavailable("queue unavailable (fake)")
        self.enqueued.append((run_id, delay_seconds))

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        if not self.healthy:
            raise QueueUnavailable("queue unavailable (fake)")
        self.resume_jobs.append((run_id, approval_id or ""))

    def enqueue_diff(self, diff_id: str) -> None:
        if self.fail_next:
            self.fail_next = False
            raise QueueUnavailable("queue unavailable (fake)")
        if not self.healthy:
            raise QueueUnavailable("queue unavailable (fake)")
        self.enqueued_diffs.append(diff_id)

    def ping(self) -> bool:
        return self.healthy


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        database_url="sqlite://",
        redis_url="redis://unused",
        api_default_page_size=20,
        api_max_page_size=100,
        run_default_timeout_seconds=30,
        run_default_max_attempts=3,
        run_retry_base_seconds=1.0,
        run_retry_cap_seconds=60.0,
        run_stale_after_seconds=60,
        run_input_max_bytes=16_384,
        worker_id="test-worker",
    )


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def repo() -> InMemoryRepository:
    return InMemoryRepository()


@pytest.fixture
def queue() -> FakeQueue:
    return FakeQueue()


@pytest.fixture
def env(test_settings, clock, repo, queue):
    app = create_app(settings=test_settings, repository=repo, queue=queue, clock=clock)
    client = TestClient(app)
    service = RunService(repo, clock, test_settings)
    return types.SimpleNamespace(
        app=app,
        client=client,
        repo=repo,
        queue=queue,
        clock=clock,
        settings=test_settings,
        service=service,
    )


def run_payload(**overrides):
    payload = {
        "agent_name": "echo",
        "agent_version": "0.1.0",
        "input": {"message": "hello"},
        "timeout_seconds": 30,
        "max_attempts": 3,
    }
    payload.update(overrides)
    return payload
