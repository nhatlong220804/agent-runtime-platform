from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from agent_platform.api.app import create_app
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.status import RunStatus
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.policy.contracts import PolicyRule
from agent_platform.service.runs import RunService
from agent_platform.worker.tool_runner import ToolCallingRunner
from agent_platform.worker.worker import Worker

SERVER_PAYLOAD = {
    "name": "policy-tools",
    "transport": "stdio",
    "endpoint": "python -m policy_tools",
    "version": "1.0.0",
    "env_refs": [],
}
SEARCH_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}


class _FakeQueue:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, float]] = []
        self.resume_jobs: list[tuple[str, str]] = []

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        self.enqueued.append((run_id, delay_seconds))

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        self.resume_jobs.append((run_id, approval_id or ""))

    def ping(self) -> bool:
        return True


class ApprovalEnv:
    def __init__(self, test_settings):
        self.settings = test_settings
        self.clock = FakeClock()
        self.repo = InMemoryRepository()
        self.queue = _FakeQueue()
        self.adapter = FakeToolAdapter()
        self.adapter.add_tool(
            "search_policy",
            lambda arguments: {"query": arguments["query"], "items": []},
            input_schema=SEARCH_SCHEMA,
            output_schema={"type": "object"},
            risk_class="read_only",
        )
        self.app = create_app(
            settings=test_settings,
            repository=self.repo,
            queue=self.queue,
            clock=self.clock,
            mcp_adapter=self.adapter,
        )
        self.client = TestClient(self.app)
        self.service = RunService(self.repo, self.clock, test_settings)
        server = self.client.post("/mcp/servers", json=SERVER_PAYLOAD)
        assert server.status_code == 201, server.text
        discovered = self.client.post(
            f"/mcp/servers/{server.json()['id']}/discover"
        )
        assert discovered.status_code == 200, discovered.text
        self.repo.create_policy_rule(
            PolicyRule(
                id=str(uuid.uuid4()),
                rule_version=1,
                tool_name="search_policy",
                tool_version="1.0.0",
                effect="require_approval",
                conditions={},
                priority=100,
                enabled=True,
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
                created_by="admin",
            )
        )

    def new_running_run(self):
        run = self.service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "approval api test"},
            idempotency_key=f"approval-api-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run
        claimed = self.service.claim(run.id, worker_id="worker-test")
        assert claimed is not None and claimed.attempt_token is not None
        return claimed

    def new_queued_run(self, *, input=None):
        return self.service.create_run(
            agent_name="echo",
            agent_version="0.1.0",
            input={"message": "approval api test"} if input is None else input,
            idempotency_key=f"approval-api-{uuid.uuid4().hex[:10]}",
            timeout_seconds=60,
            max_attempts=3,
        ).run

    def worker(self) -> Worker:
        return Worker(
            self.repo,
            self.clock,
            self.settings,
            runner=ToolCallingRunner(self.app.state.tool_gateway),
            worker_id="worker-api",
        )

    def request_approval(self, *, step=1, arguments=None):
        run = self.new_running_run()
        response = self.client.post(
            "/tool-calls",
            json={
                "run_id": run.id,
                "attempt_token": run.attempt_token,
                "tool": {"name": "search_policy", "version": "1.0.0"},
                "arguments": {"query": "late fee"} if arguments is None else arguments,
                "step": step,
            },
        )
        assert response.status_code == 202, response.text
        return run, response.json()


@pytest.fixture
def approval_env(test_settings):
    return ApprovalEnv(test_settings)


def test_list_approvals_returns_pending_with_tool_and_arguments_summary(approval_env):
    env = approval_env
    run, requested = env.request_approval(arguments={"query": "late fee", "k": 3})

    response = env.client.get("/approvals", params={"status": "pending"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1 and len(body["items"]) == 1
    item = body["items"][0]
    assert item["id"] == requested["approval_id"]
    assert item["tool_call_id"] == requested["tool_call_id"]
    assert item["run_id"] == run.id
    assert item["attempt_token"] == run.attempt_token
    assert item["tool_name"] == "search_policy"
    assert item["tool_version"] == "1.0.0"
    assert item["step"] == 1
    assert item["arguments_summary"]["keys"] == ["k", "query"]
    assert item["arguments_summary"]["size_bytes"] > 0
    assert item["status"] == "pending"
    assert item["reason"] == "policy requires approval for search_policy@1.0.0"
    assert item["expires_at"] == requested["expires_at"]
    assert item["decision"] is None and item["decided_by"] is None
    assert item["decision_reason"] is None and item["decided_at"] is None
    assert item["used_at"] is None and item["used_by_tool_call_id"] is None
    # Listing exposes argument keys/size only, never raw argument values.
    assert "late fee" not in response.text

    all_items = env.client.get("/approvals").json()
    assert all_items["count"] == 1
    assert all_items["items"][0]["id"] == requested["approval_id"]
    approved = env.client.get("/approvals", params={"status": "approved"}).json()
    assert approved == {"items": [], "count": 0}
    invalid = env.client.get("/approvals", params={"status": "bogus"})
    assert invalid.status_code == 422


def test_decide_approve_idempotent_records_audit_and_conflict_returns_409(approval_env):
    env = approval_env
    run, requested = env.request_approval()
    approval_id = requested["approval_id"]
    payload = {"decision": "approve", "actor": "alice", "reason": "looks good"}

    response = env.client.post(f"/approvals/{approval_id}/decide", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == approval_id
    assert body["status"] == "approved"
    assert body["decision"] == "approve"
    assert body["decided_by"] == "alice"
    assert body["decision_reason"] == "looks good"
    assert body["decided_at"].endswith("Z")
    assert body["tool_name"] == "search_policy"
    assert body["run_id"] == run.id
    assert body["used_at"] is None
    assert env.repo.get_run(run.id).status is RunStatus.BLOCKED

    audits = [
        audit
        for audit in env.repo.list_audit_events(run_id=run.id)
        if audit.action == "approval.decide"
    ]
    assert len(audits) == 1
    audit = audits[0]
    assert audit.actor == "alice"
    assert audit.tool_name == "search_policy" and audit.tool_version == "1.0.0"
    assert audit.decision == "approve"
    assert audit.approval_id == approval_id
    assert audit.meta["step"] == 1 and audit.meta["status"] == "approved"

    env.clock.advance(5)
    repeated = env.client.post(f"/approvals/{approval_id}/decide", json=payload)
    assert repeated.status_code == 200
    repeat_body = repeated.json()
    assert repeat_body["decided_at"] == body["decided_at"]
    assert repeat_body["decided_by"] == "alice"
    assert repeat_body["decision_reason"] == "looks good"
    audits_after = [
        audit
        for audit in env.repo.list_audit_events(run_id=run.id)
        if audit.action == "approval.decide"
    ]
    assert len(audits_after) == 1

    conflict = env.client.post(
        f"/approvals/{approval_id}/decide",
        json={"decision": "deny", "actor": "bob", "reason": "changed my mind"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "decision_conflict"
    stored = env.repo.get_approval(approval_id)
    assert stored.status == "approved" and stored.decision == "approve"
    assert stored.decided_by == "alice"

    missing = env.client.post(
        f"/approvals/{uuid.uuid4()}/decide",
        json={"decision": "approve", "actor": "alice", "reason": "ok"},
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "approval_not_found"

    for bad in (
        {"decision": "maybe", "actor": "alice", "reason": "ok"},
        {"decision": "approve", "actor": " ", "reason": "ok"},
        {"decision": "approve", "actor": "alice", "reason": " "},
        {"decision": "approve", "actor": "alice"},
        {"decision": "approve", "actor": "alice", "reason": "ok", "extra": 1},
    ):
        bad_response = env.client.post(f"/approvals/{approval_id}/decide", json=bad)
        assert bad_response.status_code == 422, (bad, bad_response.text)


def test_decide_deny_records_denied_and_conflicts_with_late_approve(approval_env):
    env = approval_env
    run, requested = env.request_approval()
    approval_id = requested["approval_id"]
    payload = {"decision": "deny", "actor": "carol", "reason": "not allowed"}

    response = env.client.post(f"/approvals/{approval_id}/decide", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "denied" and body["decision"] == "deny"
    assert body["decided_by"] == "carol"
    assert body["decision_reason"] == "not allowed"

    repeat = env.client.post(f"/approvals/{approval_id}/decide", json=payload)
    assert repeat.status_code == 200
    assert repeat.json()["status"] == "denied"
    assert repeat.json()["decided_at"] == body["decided_at"]

    conflict = env.client.post(
        f"/approvals/{approval_id}/decide",
        json={"decision": "approve", "actor": "alice", "reason": "please"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "decision_conflict"

    denied = env.client.get("/approvals", params={"status": "denied"}).json()
    assert [item["id"] for item in denied["items"]] == [approval_id]
    assert denied["items"][0]["decided_by"] == "carol"
    assert env.repo.get_run(run.id).status is RunStatus.BLOCKED
    assert env.adapter.calls == []


def test_decide_expired_approval_returns_409_and_marks_expired(approval_env):
    env = approval_env
    _, requested = env.request_approval()
    approval_id = requested["approval_id"]
    env.clock.advance(env.settings.approval_ttl_seconds + 1)

    response = env.client.post(
        f"/approvals/{approval_id}/decide",
        json={"decision": "approve", "actor": "alice", "reason": "late"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "approval_expired"
    stored = env.repo.get_approval(approval_id)
    assert stored.status == "expired" and stored.decision is None
    assert stored.decided_by is None and stored.decided_at is None

    pending = env.client.get("/approvals", params={"status": "pending"}).json()
    assert pending == {"items": [], "count": 0}
    expired = env.client.get("/approvals", params={"status": "expired"}).json()
    assert [item["id"] for item in expired["items"]] == [approval_id]

    repeat = env.client.post(
        f"/approvals/{approval_id}/decide",
        json={"decision": "deny", "actor": "alice", "reason": "still late"},
    )
    assert repeat.status_code == 409
    assert repeat.json()["error"]["code"] == "approval_expired"


def test_decide_stale_approval_returns_409_and_marks_stale(approval_env):
    env = approval_env
    run, requested = env.request_approval()
    approval_id = requested["approval_id"]
    blocked = env.repo.get_run(run.id)
    assert blocked is not None and blocked.status is RunStatus.BLOCKED
    new_token = str(uuid.uuid4())
    updated = env.repo.guarded_update(
        run.id,
        expected_row_version=blocked.row_version,
        expected_status=RunStatus.BLOCKED,
        changes={"attempt_token": new_token, "attempt": 2},
        events=[],
        now=env.clock.now(),
    )
    assert updated is not None and updated.attempt_token == new_token

    response = env.client.post(
        f"/approvals/{approval_id}/decide",
        json={"decision": "approve", "actor": "alice", "reason": "old attempt"},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "approval_stale"
    stored = env.repo.get_approval(approval_id)
    assert stored.status == "stale" and stored.decision is None
    assert stored.decided_by is None and stored.decided_at is None

    pending = env.client.get("/approvals", params={"status": "pending"}).json()
    assert pending == {"items": [], "count": 0}
    stale = env.client.get("/approvals", params={"status": "stale"}).json()
    assert [item["id"] for item in stale["items"]] == [approval_id]


def test_decide_approve_enqueues_resume_job_and_resume_completes_run(approval_env):
    env = approval_env
    run = env.new_queued_run(
        input={
            "message": "api resume",
            "tool_calls": [
                {
                    "tool": {"name": "search_policy", "version": "1.0.0"},
                    "arguments": {"query": "late fee"},
                }
            ],
        }
    )
    worker = env.worker()
    first = worker.process_run(run.id)
    assert first.outcome == "blocked"
    assert env.adapter.calls == []

    pending = env.client.get("/approvals", params={"status": "pending"}).json()
    assert pending["count"] == 1
    approval_id = pending["items"][0]["id"]
    tool_call_id = pending["items"][0]["tool_call_id"]
    assert env.queue.resume_jobs == []

    env.clock.advance(1)
    decided = env.client.post(
        f"/approvals/{approval_id}/decide",
        json={"decision": "approve", "actor": "alice", "reason": "ok"},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    assert env.queue.resume_jobs == [(run.id, approval_id)]

    env.clock.advance(1)
    resumed = worker.resume_run(run.id, approval_id=approval_id)
    assert resumed.outcome == "succeeded"
    assert len(env.adapter.calls) == 1

    run_body = env.client.get(f"/runs/{run.id}").json()
    assert run_body["status"] == "succeeded"
    assert run_body["attempt"] == 1
    assert run_body["error_code"] is None

    approved = env.client.get("/approvals", params={"status": "approved"}).json()
    assert approved["count"] == 1
    item = approved["items"][0]
    assert item["used_at"] is not None
    assert item["used_by_tool_call_id"] == tool_call_id
    assert env.client.get("/approvals", params={"status": "pending"}).json() == {
        "items": [],
        "count": 0,
    }

    calls = env.repo.list_tool_calls(run_id=run.id)
    assert [call.status for call in calls] == ["succeeded"]
    audits = [
        audit
        for audit in env.repo.list_audit_events(run_id=run.id)
        if audit.action == "tool.call"
    ]
    assert [audit.decision for audit in audits] == ["require_approval", "allow"]
    assert audits[-1].approval_id == approval_id

    # Duplicate resume delivery is skipped, never invokes the tool twice.
    assert worker.resume_run(run.id, approval_id=approval_id).outcome == "skipped"
    assert len(env.adapter.calls) == 1
