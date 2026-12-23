#!/usr/bin/env python3
"""Generate a fully deterministic, redacted audit/history sample for M4-T14.

Uses an in-memory app with FakeClock/FakeToolAdapter and sequential deterministic UUIDs so
re-running the command produces byte-identical JSON. The sample demonstrates actor/run/
attempt/tool/version/decision/reason fields without raw output, raw arguments or secrets.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent_platform.api.app import create_app  # noqa: E402
from agent_platform.config import Settings  # noqa: E402
from agent_platform.db.memory import InMemoryRepository  # noqa: E402
from agent_platform.domain.clock import FakeClock  # noqa: E402
from agent_platform.mcp.adapters.fake import FakeToolAdapter  # noqa: E402
from agent_platform.service.runs import RunService  # noqa: E402

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
    "additionalProperties": False,
}
SQL_SCHEMA = {
    "type": "object",
    "properties": {"sql": {"type": "string"}},
    "required": ["sql"],
    "additionalProperties": False,
}


class _Queue:
    def __init__(self) -> None:
        self.resume_jobs: list[tuple[str, str]] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        pass

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        self.resume_jobs.append((run_id, approval_id or ""))

    def ping(self) -> bool:
        return True


class _SequentialUUID:
    def __init__(self) -> None:
        self.value = 0

    def __call__(self) -> uuid.UUID:
        self.value += 1
        return uuid.UUID(int=self.value)


@contextmanager
def deterministic_uuids() -> Iterator[None]:
    original = uuid.uuid4
    generator = _SequentialUUID()
    uuid.uuid4 = generator  # type: ignore[assignment]
    try:
        yield
    finally:
        uuid.uuid4 = original  # type: ignore[assignment]


def build_audit_sample() -> dict[str, Any]:
    from fastapi.testclient import TestClient

    with deterministic_uuids():
        settings = Settings()
        clock = FakeClock()
        repo = InMemoryRepository()
        queue = _Queue()
        adapter = FakeToolAdapter()
        adapter.add_tool(
            "search_policy",
            lambda arguments: {
                "items": [{"text": "late fee policy"}],
                "raw_marker": "RAW-OUTPUT-MUST-NOT-APPEAR",
            },
            input_schema=SEARCH_SCHEMA,
            output_schema={"type": "object"},
            risk_class="read_only",
        )
        adapter.add_tool(
            "query_sql",
            lambda arguments: {"rows": [], "sql": arguments["sql"]},
            input_schema=SQL_SCHEMA,
            output_schema={"type": "object"},
            risk_class="read_only",
        )
        app = create_app(
            settings=settings,
            repository=repo,
            queue=queue,
            clock=clock,
            mcp_adapter=adapter,
        )
        client = TestClient(app)
        server = client.post(
            "/mcp/servers",
            json={
                "name": "rag-workload",
                "transport": "stdio",
                "endpoint": "in-process://rag-workload",
                "version": "1.0.0",
                "env_refs": [],
            },
        )
        assert server.status_code == 201, server.text
        discovered = client.post(f"/mcp/servers/{server.json()['id']}/discover")
        assert discovered.status_code == 200, discovered.text
        for tool_name, effect in (
            ("search_policy", "allow"),
            ("query_sql", "require_approval"),
        ):
            policy = client.post(
                "/policies",
                json={
                    "scope": {"tool": tool_name, "version": "1.0.0"},
                    "effect": effect,
                    "conditions": {},
                    "priority": 100,
                },
            )
            assert policy.status_code == 201, policy.text

        service = RunService(repo, clock, settings)
        run = service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "audit sample"},
            idempotency_key="audit-sample-v1",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = service.claim(run.id, worker_id="worker-audit-sample")
        assert claimed is not None and claimed.attempt_token is not None
        token = str(claimed.attempt_token)

        def call(tool_name: str, arguments: dict[str, Any], step: int):
            return client.post(
                "/tool-calls",
                json={
                    "run_id": run.id,
                    "attempt_token": token,
                    "tool": {"name": tool_name, "version": "1.0.0"},
                    "arguments": arguments,
                    "step": step,
                },
            )

        clock.advance(1)
        ok = call("search_policy", {"query": "late fee"}, 1)
        assert ok.status_code == 200 and ok.json()["outcome"] == "succeeded"
        clock.advance(1)
        bad = call("search_policy", {"query": 123}, 2)
        assert bad.status_code == 200 and bad.json()["outcome"] == "denied"
        clock.advance(1)
        pending = call("query_sql", {"sql": "SELECT 1"}, 3)
        assert pending.status_code == 202, pending.text
        approval_id = pending.json()["approval_id"]
        clock.advance(1)
        decided = client.post(
            f"/approvals/{approval_id}/decide",
            json={"decision": "approve", "actor": "alice", "reason": "safe"},
        )
        assert decided.status_code == 200, decided.text
        clock.advance(1)
        history = client.get(f"/runs/{run.id}/tool-calls")
        assert history.status_code == 200, history.text
        audit = client.get("/audit", params={"run_id": run.id})
        assert audit.status_code == 200, audit.text
        return {
            "run_id": run.id,
            "attempt_token": token,
            "approval_id": approval_id,
            "tool_calls": history.json(),
            "audit": audit.json(),
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=None, help="write JSON sample to this path")
    args = parser.parse_args()
    payload = json.dumps(build_audit_sample(), indent=2, sort_keys=True)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(payload + "\n", encoding="utf-8")
        print(f"wrote {output}")
    else:
        print(payload)


if __name__ == "__main__":
    main()
