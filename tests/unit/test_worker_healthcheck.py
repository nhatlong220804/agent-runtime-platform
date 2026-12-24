"""M6-T01 unit tests: worker/diff-worker container healthcheck helper."""

from __future__ import annotations

from agent_platform.worker.healthcheck import worker_health_status


class FakeRedis:
    def __init__(self, workers: dict[str, dict[str, bytes | str]]):
        self.workers = workers
        self.scan_matches: list[str] = []

    def scan_iter(self, match: str | None = None, count: int | None = None):
        self.scan_matches.append(match or "")
        return iter(self.workers)

    def hget(self, key: str, field: str):
        return self.workers.get(key, {}).get(field)


def test_worker_health_true_when_worker_registered_for_queue():
    client = FakeRedis(
        {
            "rq:worker:one": {"queues": b"other,runs"},
            "rq:worker:two": {"queues": "diffs"},
        }
    )
    assert worker_health_status(client, "runs") is True
    assert worker_health_status(client, "diffs") is True
    assert client.scan_matches == ["rq:worker:*", "rq:worker:*"]


def test_worker_health_false_when_no_matching_queue_registration():
    client = FakeRedis(
        {
            "rq:worker:one": {"queues": b"runs"},
            "rq:worker:broken": {},
            "rq:worker:empty": {"queues": b""},
        }
    )
    assert worker_health_status(client, "diffs") is False
    assert worker_health_status(client, "runs") is True


def test_worker_health_ignores_unrelated_keys():
    client = FakeRedis({"rq:queue:runs": {"queues": b"runs"}})
    assert worker_health_status(client, "runs") is False
