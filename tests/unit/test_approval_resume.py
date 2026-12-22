from __future__ import annotations

import uuid
from datetime import UTC, datetime

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import QueueUnavailable
from agent_platform.domain.models import TAXONOMY_EVENTS
from agent_platform.domain.status import RunStatus
from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.gateway import ToolGateway
from agent_platform.mcp.registry import McpRegistry
from agent_platform.policy.approvals import ApprovalService
from agent_platform.policy.contracts import PolicyRule
from agent_platform.service.runs import RunService
from agent_platform.worker.tool_runner import ToolCallingRunner
from agent_platform.worker.worker import Worker

QUERY_SQL_SCHEMA = {
    "type": "object",
    "properties": {"sql": {"type": "string"}},
    "required": ["sql"],
}
SEARCH_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}


class FakeResumeQueue:
    def __init__(self) -> None:
        self.resume_jobs: list[tuple[str, str]] = []
        self.healthy = True

    def enqueue_resume(self, run_id: str, approval_id: str | None = None) -> None:
        if not self.healthy:
            raise QueueUnavailable("queue unavailable (fake)")
        self.resume_jobs.append((run_id, approval_id or ""))

    def enqueue(self, run_id: str, delay_seconds: float = 0.0) -> None:
        pass

    def ping(self) -> bool:
        return self.healthy


def _rule(tool_name: str, effect: str) -> PolicyRule:
    return PolicyRule(
        id=str(uuid.uuid4()),
        rule_version=1,
        tool_name=tool_name,
        tool_version="1.0.0",
        effect=effect,
        conditions={},
        priority=100,
        enabled=True,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        created_by="admin",
    )


def _env():
    clock = FakeClock()
    repo = InMemoryRepository()
    settings = Settings()
    adapter = FakeToolAdapter()
    adapter.add_tool(
        "query_sql",
        lambda arguments: {"rows": [{"answer": 1}], "sql": arguments["sql"]},
        input_schema=QUERY_SQL_SCHEMA,
        output_schema={"type": "object"},
        risk_class="read_only",
    )
    adapter.add_tool(
        "search_policy",
        lambda arguments: {"query": arguments["query"], "items": [{"id": "p1"}]},
        input_schema=SEARCH_SCHEMA,
        output_schema={"type": "object"},
        risk_class="read_only",
    )
    registry = McpRegistry(repo, adapter=adapter, clock=clock)
    server = registry.register_server(
        name="policy-tools",
        transport="stdio",
        endpoint="python -m policy_tools",
        version="1.0.0",
    )
    registry.discover_server(server.id)
    repo.create_policy_rule(_rule("query_sql", "allow"))
    repo.create_policy_rule(_rule("search_policy", "require_approval"))
    queue = FakeResumeQueue()
    approvals = ApprovalService(repo, clock, queue=queue)
    runs = RunService(repo, clock, settings)
    gateway = ToolGateway(
        repo,
        adapter,
        clock,
        approval_service=approvals,
        run_service=runs,
    )
    worker = Worker(
        repo,
        clock,
        settings,
        runner=ToolCallingRunner(gateway),
        worker_id="worker-resume",
    )
    return {
        "clock": clock,
        "repo": repo,
        "settings": settings,
        "adapter": adapter,
        "queue": queue,
        "approvals": approvals,
        "runs": runs,
        "gateway": gateway,
        "worker": worker,
    }


def _create_run(env, tool_calls):
    return env["runs"].create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "approval resume", "tool_calls": tool_calls},
        idempotency_key=f"resume-{uuid.uuid4().hex[:10]}",
        timeout_seconds=60,
        max_attempts=3,
    ).run


def _script():
    return [
        {
            "tool": {"name": "query_sql", "version": "1.0.0"},
            "arguments": {"sql": "SELECT 1"},
        },
        {
            "tool": {"name": "search_policy", "version": "1.0.0"},
            "arguments": {"query": "late fee"},
        },
    ]


def _adapter_counts(adapter):
    counts: dict[str, int] = {}
    for call in adapter.calls:
        counts[call["tool_name"]] = counts.get(call["tool_name"], 0) + 1
    return counts


def test_worker_tool_script_blocks_and_resumes_same_attempt_once():
    env = _env()
    run = _create_run(env, _script())

    first = env["worker"].process_run(run.id)
    assert first.outcome == "blocked"
    assert _adapter_counts(env["adapter"]) == {"query_sql": 1}

    blocked = env["repo"].get_run(run.id)
    assert blocked is not None
    assert blocked.status is RunStatus.BLOCKED
    assert blocked.attempt == 1
    original_token = blocked.attempt_token
    assert original_token is not None
    assert blocked.lease_owner is None and blocked.lease_expires_at is None
    assert blocked.state["step_cursor"] == 2
    assert blocked.state["pending_tool_call_id"] is not None
    assert blocked.state["approval_id"] is not None

    calls = env["repo"].list_tool_calls(run_id=run.id)
    assert [call.status for call in calls] == ["succeeded", "awaiting_approval"]
    assert calls[0].step == 1 and calls[1].step == 2
    assert blocked.state["pending_tool_call_id"] == calls[1].id
    approval = env["repo"].get_approval(blocked.state["approval_id"])
    assert approval is not None and approval.status == "pending"
    assert approval.tool_call_id == calls[1].id
    assert env["queue"].resume_jobs == []

    events, _ = env["repo"].list_events(run.id, limit=100)
    assert [event.type for event in events] == [
        "run.created",
        "run.queued",
        "run.started",
        "approval.requested",
    ]

    env["clock"].advance(1)
    decided = env["approvals"].decide(
        approval.id, decision="approve", actor="alice", reason="ok"
    )
    assert decided.status == "approved"
    assert env["queue"].resume_jobs == [(run.id, approval.id)]
    assert env["adapter"].calls and _adapter_counts(env["adapter"]) == {"query_sql": 1}

    env["clock"].advance(1)
    resumed = env["worker"].resume_run(run.id, approval_id=approval.id)
    assert resumed.outcome == "succeeded"
    assert _adapter_counts(env["adapter"]) == {"query_sql": 1, "search_policy": 1}

    final = env["repo"].get_run(run.id)
    assert final is not None
    assert final.status is RunStatus.SUCCEEDED
    assert final.attempt == 1
    assert final.attempt_token is None  # terminal transitions clear the lease token
    assert final.lease_owner is None and final.lease_expires_at is None
    assert final.finished_at is not None
    assert final.state["step_cursor"] == 3
    assert "pending_tool_call_id" not in final.state
    assert "approval_id" not in final.state
    assert final.output["steps_completed"] == 2
    assert final.output["resumed_from_step"] == 2
    assert len(final.output["tool_results"]) == 1
    assert final.output["tool_results"][0]["status"] == "ok"

    calls = env["repo"].list_tool_calls(run_id=run.id)
    assert [call.status for call in calls] == ["succeeded", "succeeded"]
    assert calls[1].id == blocked.state["pending_tool_call_id"]
    assert calls[1].approval_id == approval.id
    assert calls[1].finished_at is not None

    used = env["repo"].get_approval(approval.id)
    assert used is not None
    assert used.attempt_token == original_token
    assert used.status == "approved" and used.decision == "approve"
    assert used.used_at is not None
    assert used.used_by_tool_call_id == calls[1].id
    assert calls[1].attempt_token == original_token

    audits = env["repo"].list_audit_events(run_id=run.id)
    tool_audits = [audit for audit in audits if audit.action == "tool.call"]
    assert len(audits) == 4 and len(tool_audits) == 3
    assert [audit.decision for audit in tool_audits].count("allow") == 2
    assert [audit.decision for audit in tool_audits].count("require_approval") == 1
    decision_audits = [
        audit for audit in audits if audit.action == "approval.decide"
    ]
    assert len(decision_audits) == 1
    assert decision_audits[0].decision == "approve"
    assert decision_audits[0].approval_id == approval.id
    resumed_audit = next(
        audit
        for audit in tool_audits
        if audit.decision == "allow" and audit.approval_id == approval.id
    )
    assert resumed_audit.tool_name == "search_policy"
    assert resumed_audit.meta["step"] == 2
    assert resumed_audit.meta["status"] == "succeeded"
    require_audit = next(
        audit for audit in tool_audits if audit.decision == "require_approval"
    )
    assert require_audit.approval_id == approval.id
    assert require_audit.meta["step"] == 2

    events, _ = env["repo"].list_events(run.id, limit=100)
    assert [event.type for event in events] == [
        "run.created",
        "run.queued",
        "run.started",
        "approval.requested",
        "run.resumed",
        "run.succeeded",
    ]
    resumed_event = events[4]
    assert resumed_event.from_status is RunStatus.BLOCKED
    assert resumed_event.to_status is RunStatus.RUNNING
    assert resumed_event.attempt == 1
    assert "run.resumed" in TAXONOMY_EVENTS
    assert resumed_event.details == {
        "approval_id": approval.id,
        "step_cursor": 2,
    }
    assert events[-1].attempt == 1

    # Duplicate resume jobs and normal worker claims are skipped, with no extra side effects.
    assert env["worker"].resume_run(run.id, approval_id=approval.id).outcome == "skipped"
    assert env["worker"].process_run(run.id).outcome == "skipped"
    assert _adapter_counts(env["adapter"]) == {"query_sql": 1, "search_policy": 1}
    events_after, _ = env["repo"].list_events(run.id, limit=100)
    assert len(events_after) == len(events)


def test_resume_expired_approval_fails_run_without_invoking_tool():
    env = _env()
    run = _create_run(env, [_script()[1]])
    assert env["worker"].process_run(run.id).outcome == "blocked"
    blocked = env["repo"].get_run(run.id)
    approval = env["repo"].get_approval(blocked.state["approval_id"])
    env["approvals"].decide(approval.id, decision="approve", actor="alice", reason="ok")
    env["clock"].advance(env["settings"].approval_ttl_seconds + 1)

    outcome = env["worker"].resume_run(run.id, approval_id=approval.id)
    assert outcome.outcome == "failed"
    assert _adapter_counts(env["adapter"]) == {}

    final = env["repo"].get_run(run.id)
    assert final.status is RunStatus.FAILED
    assert final.error_code == "approval_expired"
    call = env["repo"].list_tool_calls(run_id=run.id)[0]
    assert call.attempt_token == blocked.attempt_token
    assert call.status == "denied_by_policy"
    assert call.reason_code == "approval_expired"
    expired = env["repo"].get_approval(approval.id)
    assert expired is not None and expired.status == "expired"
    assert expired.attempt_token == blocked.attempt_token
    audits = env["repo"].list_audit_events(run_id=run.id)
    assert audits[-1].decision == "deny"
    assert audits[-1].reason_code == "approval_expired"
    assert audits[-1].approval_id == approval.id
    events, _ = env["repo"].list_events(run.id, limit=100)
    assert [event.type for event in events] == [
        "run.created",
        "run.queued",
        "run.started",
        "approval.requested",
        "run.resumed",
        "run.failed",
    ]


def test_resume_rejects_changed_arguments_at_pending_step():
    env = _env()
    run = _create_run(env, [_script()[1]])
    assert env["worker"].process_run(run.id).outcome == "blocked"
    blocked = env["repo"].get_run(run.id)
    approval = env["repo"].get_approval(blocked.state["approval_id"])
    env["approvals"].decide(approval.id, decision="approve", actor="alice", reason="ok")
    resumed = env["runs"].claim_resume(
        run.id, worker_id="worker-resume", approval_id=approval.id
    )
    assert resumed is not None and resumed.status is RunStatus.RUNNING

    altered = env["gateway"].handle_tool_call(
        run_id=run.id,
        attempt_token=str(resumed.attempt_token),
        tool_name="search_policy",
        tool_version="1.0.0",
        arguments={"query": "different query"},
        step=1,
    )
    assert altered.status_code == 200
    assert altered.body["outcome"] == "denied"
    assert altered.body["reason_code"] == "replay_rejected"
    assert _adapter_counts(env["adapter"]) == {}
    assert env["repo"].get_approval(approval.id).used_at is None

    original = env["gateway"].handle_tool_call(
        run_id=run.id,
        attempt_token=str(resumed.attempt_token),
        tool_name="search_policy",
        tool_version="1.0.0",
        arguments={"query": "late fee"},
        step=1,
    )
    assert original.status_code == 200
    assert original.body["outcome"] == "succeeded"
    assert _adapter_counts(env["adapter"]) == {"search_policy": 1}
    assert env["repo"].get_approval(approval.id).used_at is not None


def test_claim_resume_requires_blocked_run_and_matching_approval():
    env = _env()
    run = _create_run(env, [_script()[1]])
    assert env["runs"].claim_resume(run.id, worker_id="worker-resume") is None
    assert env["worker"].process_run(run.id).outcome == "blocked"
    blocked = env["repo"].get_run(run.id)
    approval_id = blocked.state["approval_id"]

    assert (
        env["runs"].claim_resume(
            run.id, worker_id="worker-resume", approval_id=str(uuid.uuid4())
        )
        is None
    )
    resumed = env["runs"].claim_resume(
        run.id, worker_id="worker-resume", approval_id=approval_id
    )
    assert resumed is not None
    assert resumed.status is RunStatus.RUNNING
    assert resumed.attempt_token == blocked.attempt_token
    assert resumed.attempt == blocked.attempt
    assert resumed.lease_owner == "worker-resume"
    assert resumed.lease_expires_at is not None
    assert env["runs"].claim_resume(run.id, worker_id="worker-b") is None
