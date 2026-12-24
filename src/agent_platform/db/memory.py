"""In-memory repository with the same contract as the SQL repository.

Used by unit/API tests (deterministic, no services). It uses one lock so guarded updates and
concurrent claim tests behave like single-row transactions. It is NOT a substitute for the
PostgreSQL integration suite for proving database concurrency.
"""

from __future__ import annotations

import copy
import threading
import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from typing import Any

from ..diff.contracts import DiffItem, DiffJob
from ..domain.errors import (
    AgentVersionConflict,
    ApprovalExists,
    BudgetExists,
    IdempotencyKeyExists,
    McpServerNameExists,
    PolicyRuleNotFound,
    ToolCallExists,
    ToolDefinitionExists,
    TriggerKeyExists,
)
from ..domain.models import Run, RunEvent, Schedule
from ..domain.status import RunStatus
from ..fixtures.contracts import Fixture, FixtureSet
from ..mcp.contracts import AuditEvent, McpServer, ToolCall, ToolDefinition
from ..model.contracts import ModelCall, RunBudget
from ..policy.approvals import Approval
from ..policy.contracts import PolicyRule
from ..versions.contracts import Agent, AgentVersion


def _clone_run(run: Run) -> Run:
    return copy.deepcopy(run)


class InMemoryRepository:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._runs: dict[str, Run] = {}
        self._events: dict[str, list[RunEvent]] = {}
        self._schedules: dict[str, Schedule] = {}
        self._mcp_servers: dict[str, McpServer] = {}
        self._tool_definitions: dict[str, ToolDefinition] = {}
        self._policy_rules: dict[str, PolicyRule] = {}
        self._tool_calls: dict[str, ToolCall] = {}
        self._approvals: dict[str, Approval] = {}
        self._run_budgets: dict[str, RunBudget] = {}
        self._model_calls: dict[str, ModelCall] = {}
        self._audit_events: dict[str, AuditEvent] = {}
        self._agents: dict[str, Agent] = {}
        self._agent_versions: dict[str, AgentVersion] = {}
        self._fixture_sets: dict[str, FixtureSet] = {}
        self._fixtures: dict[str, Fixture] = {}
        self._diff_jobs: dict[str, DiffJob] = {}
        self._diff_items: dict[str, DiffItem] = {}
        self.healthy = True

    def ping(self) -> bool:
        return self.healthy

    def get_run(self, run_id: str) -> Run | None:
        with self._lock:
            run = self._runs.get(run_id)
            return _clone_run(run) if run is not None else None

    def find_by_idempotency(self, agent_name: str, idempotency_key: str) -> Run | None:
        with self._lock:
            for run in self._runs.values():
                if run.agent_name == agent_name and run.idempotency_key == idempotency_key:
                    return _clone_run(run)
        return None

    def find_by_trigger_key(self, trigger_key: str) -> Run | None:
        with self._lock:
            for run in self._runs.values():
                if run.trigger_key == trigger_key:
                    return _clone_run(run)
        return None

    def list_runs(
        self,
        *,
        status: str | None = None,
        agent_name: str | None = None,
        limit: int = 20,
        offset: int = 0,
        trigger_type: str | None = None,
    ) -> tuple[list[Run], int]:
        with self._lock:
            runs = list(self._runs.values())
            if status is not None:
                runs = [r for r in runs if str(r.status) == str(status)]
            if agent_name is not None:
                runs = [r for r in runs if r.agent_name == agent_name]
            if trigger_type is not None:
                runs = [r for r in runs if r.trigger_type == trigger_type]
            runs.sort(key=lambda r: (r.created_at, r.id), reverse=True)
            total = len(runs)
            page = runs[offset : offset + limit]
            return [_clone_run(r) for r in page], total

    def list_events(
        self,
        run_id: str,
        limit: int = 20,
        offset: int = 0,
        after_seq: int | None = None,
    ) -> tuple[list[RunEvent], int]:
        with self._lock:
            events = sorted(self._events.get(run_id, []), key=lambda e: e.seq or 0)
            if after_seq is not None:
                events = [e for e in events if (e.seq or 0) > after_seq]
            total = len(events)
            page = events[offset : offset + limit]
            return [copy.deepcopy(e) for e in page], total

    def get_schedule(self, schedule_id: str) -> Schedule | None:
        with self._lock:
            schedule = self._schedules.get(schedule_id)
            return copy.deepcopy(schedule) if schedule is not None else None

    def create_schedule(self, schedule: Schedule) -> Schedule:
        with self._lock:
            if schedule.id in self._schedules:
                raise ValueError("schedule id already exists")
            self._schedules[schedule.id] = copy.deepcopy(schedule)
            return copy.deepcopy(schedule)

    def list_schedules(self, *, enabled: bool | None = None) -> list[Schedule]:
        with self._lock:
            items = list(self._schedules.values())
            if enabled is not None:
                items = [s for s in items if s.enabled == enabled]
            items.sort(key=lambda s: (s.next_run_at, s.id))
            return [copy.deepcopy(s) for s in items]

    def update_schedule(self, schedule: Schedule) -> Schedule | None:
        with self._lock:
            if schedule.id not in self._schedules:
                return None
            self._schedules[schedule.id] = copy.deepcopy(schedule)
            return copy.deepcopy(schedule)

    # -- MCP registry -----------------------------------------------------

    def create_mcp_server(self, server: McpServer) -> McpServer:
        with self._lock:
            if any(existing.name == server.name for existing in self._mcp_servers.values()):
                raise McpServerNameExists(f"mcp server {server.name!r} already exists")
            stored = copy.deepcopy(server)
            self._mcp_servers[stored.id] = stored
            return copy.deepcopy(stored)

    def get_mcp_server(self, server_id: str) -> McpServer | None:
        with self._lock:
            server = self._mcp_servers.get(server_id)
            return copy.deepcopy(server) if server is not None else None

    def find_mcp_server_by_name(self, name: str) -> McpServer | None:
        with self._lock:
            for server in self._mcp_servers.values():
                if server.name == name:
                    return copy.deepcopy(server)
        return None

    def list_mcp_servers(self) -> list[McpServer]:
        with self._lock:
            servers = sorted(
                self._mcp_servers.values(), key=lambda server: (server.name, server.id)
            )
            return [copy.deepcopy(server) for server in servers]

    def update_mcp_server_health(
        self, server_id: str, health: str, checked_at: datetime
    ) -> McpServer | None:
        with self._lock:
            server = self._mcp_servers.get(server_id)
            if server is None:
                return None
            updated = replace(server, health=health, health_checked_at=checked_at)
            self._mcp_servers[server_id] = updated
            return copy.deepcopy(updated)

    def get_tool_definition(
        self, server_id: str, name: str, version: str
    ) -> ToolDefinition | None:
        with self._lock:
            for tool in self._tool_definitions.values():
                if (
                    tool.server_id == server_id
                    and tool.name == name
                    and tool.version == version
                ):
                    return copy.deepcopy(tool)
        return None

    def create_tool_definition(self, tool: ToolDefinition) -> ToolDefinition:
        with self._lock:
            for existing in self._tool_definitions.values():
                if (
                    existing.server_id == tool.server_id
                    and existing.name == tool.name
                    and existing.version == tool.version
                ):
                    raise ToolDefinitionExists(
                        f"tool {tool.name}@{tool.version} already exists"
                    )
            stored = copy.deepcopy(tool)
            self._tool_definitions[stored.id] = stored
            return copy.deepcopy(stored)

    def list_tool_definitions(
        self,
        *,
        server_id: str | None = None,
        name: str | None = None,
    ) -> list[ToolDefinition]:
        with self._lock:
            tools = list(self._tool_definitions.values())
            if server_id is not None:
                tools = [tool for tool in tools if tool.server_id == server_id]
            if name is not None:
                tools = [tool for tool in tools if tool.name == name]
            tools.sort(key=lambda tool: (tool.server_id, tool.name, tool.version, tool.id))
            return [copy.deepcopy(tool) for tool in tools]

    # -- M5 fixture sets -------------------------------------------------

    def create_fixture_set(
        self, fixture_set: FixtureSet, fixtures: Sequence[Fixture]
    ) -> FixtureSet:
        with self._lock:
            stored_set = copy.deepcopy(fixture_set)
            stored_fixtures = []
            existing_names = {
                fixture.name
                for fixture in self._fixtures.values()
                if fixture.set_id == stored_set.id
            }
            for fixture in fixtures:
                if fixture.set_id != stored_set.id:
                    raise ValueError("fixture set_id must match fixture_set.id")
                if fixture.name in existing_names:
                    raise ValueError(f"duplicate fixture name {fixture.name!r}")
                existing_names.add(fixture.name)
                stored_fixtures.append(copy.deepcopy(fixture))
            self._fixture_sets[stored_set.id] = stored_set
            for fixture in stored_fixtures:
                self._fixtures[fixture.id] = fixture
            return copy.deepcopy(stored_set)

    def get_fixture_set(self, set_id: str) -> FixtureSet | None:
        with self._lock:
            fixture_set = self._fixture_sets.get(set_id)
            return copy.deepcopy(fixture_set) if fixture_set is not None else None

    def find_fixture_set_by_hash(self, set_hash: str) -> FixtureSet | None:
        with self._lock:
            matches = [
                fixture_set
                for fixture_set in self._fixture_sets.values()
                if fixture_set.hash == set_hash
            ]
            if not matches:
                return None
            return copy.deepcopy(min(matches, key=lambda item: item.created_at))

    def list_fixture_sets(self) -> list[FixtureSet]:
        with self._lock:
            sets = [copy.deepcopy(item) for item in self._fixture_sets.values()]
            sets.sort(key=lambda item: (item.name, item.id))
            sets.sort(key=lambda item: item.created_at, reverse=True)
            return sets

    def list_fixtures(
        self, set_id: str, *, limit: int = 20, offset: int = 0
    ) -> tuple[list[Fixture], int]:
        with self._lock:
            fixtures = [
                copy.deepcopy(fixture)
                for fixture in self._fixtures.values()
                if fixture.set_id == set_id
            ]
            fixtures.sort(key=lambda item: (item.name, item.id))
            total = len(fixtures)
            return fixtures[offset : offset + limit], total

    # -- M5 diff jobs and items ------------------------------------------

    def create_diff_job(self, job: DiffJob) -> DiffJob:
        with self._lock:
            if job.id in self._diff_jobs:
                raise ValueError("diff job id already exists")
            self._diff_jobs[job.id] = copy.deepcopy(job)
            return copy.deepcopy(job)

    def get_diff_job(self, diff_id: str) -> DiffJob | None:
        with self._lock:
            job = self._diff_jobs.get(diff_id)
            return copy.deepcopy(job) if job is not None else None

    def list_diff_jobs(self, *, status: str | None = None) -> list[DiffJob]:
        with self._lock:
            jobs = list(self._diff_jobs.values())
            if status is not None:
                jobs = [job for job in jobs if job.status == status]
            jobs.sort(key=lambda job: (job.created_at, job.id), reverse=True)
            return [copy.deepcopy(job) for job in jobs]

    def transition_diff_job(
        self,
        diff_id: str,
        *,
        expected_status: str,
        to_status: str,
        changes: dict[str, Any],
    ) -> DiffJob | None:
        with self._lock:
            current = self._diff_jobs.get(diff_id)
            if current is None or current.status != expected_status:
                return None
            updated = replace(current, status=to_status, **changes)
            self._diff_jobs[diff_id] = updated
            return copy.deepcopy(updated)

    def create_diff_items(self, items: Sequence[DiffItem]) -> list[DiffItem]:
        with self._lock:
            seen = {
                (item.diff_id, item.fixture_id) for item in self._diff_items.values()
            }
            for item in items:
                key = (item.diff_id, item.fixture_id)
                if key in seen:
                    raise ValueError("duplicate diff item fixture")
                seen.add(key)
            stored = [copy.deepcopy(item) for item in items]
            for item in stored:
                self._diff_items[item.id] = item
            return [copy.deepcopy(item) for item in stored]

    def list_diff_items(self, diff_id: str) -> list[DiffItem]:
        with self._lock:
            fixtures = {fixture.id: fixture for fixture in self._fixtures.values()}
            items = [
                copy.deepcopy(item)
                for item in self._diff_items.values()
                if item.diff_id == diff_id
            ]
            items.sort(
                key=lambda item: (
                    fixtures[item.fixture_id].name if item.fixture_id in fixtures else "",
                    item.fixture_id,
                    item.id,
                )
            )
            return items

    # -- M5 agent/version registry ---------------------------------------

    def get_agent_by_name(self, name: str) -> Agent | None:
        with self._lock:
            for agent in self._agents.values():
                if agent.name == name:
                    return copy.deepcopy(agent)
            return None

    def ensure_agent(self, name: str, created_at: datetime) -> Agent:
        with self._lock:
            for agent in self._agents.values():
                if agent.name == name:
                    return copy.deepcopy(agent)
            agent = Agent(id=str(uuid.uuid4()), name=name, created_at=created_at)
            self._agents[agent.id] = agent
            return copy.deepcopy(agent)

    def create_agent_version(self, version: AgentVersion) -> AgentVersion:
        with self._lock:
            for existing in self._agent_versions.values():
                if (
                    existing.agent_id == version.agent_id
                    and existing.version == version.version
                ):
                    raise AgentVersionConflict(
                        f"agent version {version.version} already exists"
                    )
            stored = copy.deepcopy(version)
            self._agent_versions[stored.id] = stored
            return copy.deepcopy(stored)

    def get_agent_version(self, version_id: str) -> AgentVersion | None:
        with self._lock:
            version = self._agent_versions.get(version_id)
            return copy.deepcopy(version) if version is not None else None

    def list_agent_versions(self, agent_id: str) -> list[AgentVersion]:
        with self._lock:
            versions = [
                version
                for version in self._agent_versions.values()
                if version.agent_id == agent_id
            ]
            versions.sort(key=lambda item: (item.created_at, item.version, item.id))
            return [copy.deepcopy(version) for version in versions]

    def find_tool_definition(self, name: str, version: str) -> ToolDefinition | None:
        with self._lock:
            for tool in self._tool_definitions.values():
                if tool.name == name and tool.version == version:
                    return copy.deepcopy(tool)
            return None

    # -- M4 policy rules, tool calls and audit ----------------------------

    def create_policy_rule(self, rule: PolicyRule) -> PolicyRule:
        with self._lock:
            stored = copy.deepcopy(rule)
            self._policy_rules[stored.id] = stored
            return copy.deepcopy(stored)

    def get_policy_rule(self, rule_id: str) -> PolicyRule | None:
        with self._lock:
            rule = self._policy_rules.get(rule_id)
            return copy.deepcopy(rule) if rule is not None else None

    def supersede_policy_rule(
        self, old_rule_id: str, new_rule: PolicyRule
    ) -> PolicyRule:
        with self._lock:
            old = self._policy_rules.get(old_rule_id)
            if old is None:
                raise PolicyRuleNotFound(f"policy rule {old_rule_id} not found")
            self._policy_rules[old_rule_id] = replace(old, enabled=False)
            stored = copy.deepcopy(new_rule)
            self._policy_rules[stored.id] = stored
            return copy.deepcopy(stored)

    def list_policy_rules(
        self, *, enabled: bool | None = None, tool_name: str | None = None
    ) -> list[PolicyRule]:
        with self._lock:
            rules = list(self._policy_rules.values())
            if enabled is not None:
                rules = [rule for rule in rules if rule.enabled == enabled]
            if tool_name is not None:
                rules = [rule for rule in rules if rule.tool_name == tool_name]
            rules.sort(
                key=lambda rule: (-rule.priority, -rule.rule_version, rule.id)
            )
            return [copy.deepcopy(rule) for rule in rules]

    def create_tool_call(self, call: ToolCall) -> ToolCall:
        with self._lock:
            for existing in self._tool_calls.values():
                if (
                    existing.run_id == call.run_id
                    and existing.attempt_token == call.attempt_token
                    and existing.step == call.step
                ):
                    raise ToolCallExists(
                        f"tool call step {call.step} already exists for attempt"
                    )
            stored = copy.deepcopy(call)
            self._tool_calls[stored.id] = stored
            return copy.deepcopy(stored)

    def get_tool_call(self, tool_call_id: str) -> ToolCall | None:
        with self._lock:
            call = self._tool_calls.get(tool_call_id)
            return copy.deepcopy(call) if call is not None else None

    def get_tool_call_by_step(
        self, run_id: str, attempt_token: str, step: int
    ) -> ToolCall | None:
        with self._lock:
            for call in self._tool_calls.values():
                if (
                    call.run_id == run_id
                    and call.attempt_token == str(attempt_token)
                    and call.step == step
                ):
                    return copy.deepcopy(call)
        return None

    def update_tool_call(self, tool_call_id: str, **changes: Any) -> ToolCall | None:
        with self._lock:
            call = self._tool_calls.get(tool_call_id)
            if call is None:
                return None
            allowed = {
                "status",
                "policy_rule_id",
                "reason_code",
                "started_at",
                "finished_at",
                "latency_ms",
                "output_bytes",
                "result_summary",
                "error_code",
                "audit_id",
                "approval_id",
            }
            updated = replace(
                call, **{key: value for key, value in changes.items() if key in allowed}
            )
            self._tool_calls[tool_call_id] = updated
            return copy.deepcopy(updated)

    def list_tool_calls(self, *, run_id: str | None = None) -> list[ToolCall]:
        with self._lock:
            calls = list(self._tool_calls.values())
            if run_id is not None:
                calls = [call for call in calls if call.run_id == run_id]
            calls.sort(key=lambda call: (call.step, call.id))
            return [copy.deepcopy(call) for call in calls]

    # -- run budgets and model calls --------------------------------------

    def create_run_budget(self, budget: RunBudget) -> RunBudget:
        with self._lock:
            if budget.run_id in self._run_budgets:
                raise BudgetExists(f"budget for run {budget.run_id} already exists")
            stored = copy.deepcopy(budget)
            self._run_budgets[stored.run_id] = stored
            return copy.deepcopy(stored)

    def get_run_budget(self, run_id: str) -> RunBudget | None:
        with self._lock:
            budget = self._run_budgets.get(run_id)
            return copy.deepcopy(budget) if budget is not None else None

    def record_model_call(
        self,
        call: ModelCall,
        *,
        tokens_in_delta: int = 0,
        tokens_out_delta: int = 0,
        cost_delta: Decimal = Decimal("0"),
        check_overrun: bool = True,
    ) -> ModelCall:
        with self._lock:
            stored = copy.deepcopy(call)
            self._model_calls[stored.id] = stored
            budget = self._run_budgets.get(call.run_id)
            if budget is not None:
                delta_cost = (
                    cost_delta if isinstance(cost_delta, Decimal) else Decimal(str(cost_delta))
                )
                new_in = budget.tokens_in_used + tokens_in_delta
                new_out = budget.tokens_out_used + tokens_out_delta
                new_cost = budget.cost_used_usd + delta_cost
                overruns = budget.overruns
                if check_overrun and (
                    new_in > budget.tokens_in_limit
                    or new_out > budget.tokens_out_limit
                    or new_cost > budget.cost_limit_usd
                ):
                    overruns += 1
                self._run_budgets[call.run_id] = replace(
                    budget,
                    tokens_in_used=new_in,
                    tokens_out_used=new_out,
                    cost_used_usd=new_cost,
                    overruns=overruns,
                )
            return copy.deepcopy(stored)

    def get_model_call(self, model_call_id: str) -> ModelCall | None:
        with self._lock:
            call = self._model_calls.get(model_call_id)
            return copy.deepcopy(call) if call is not None else None

    def list_model_calls(self, *, run_id: str | None = None) -> list[ModelCall]:
        with self._lock:
            calls = list(self._model_calls.values())
            if run_id is not None:
                calls = [call for call in calls if call.run_id == run_id]
            calls.sort(key=lambda call: (call.created_at, call.id))
            return [copy.deepcopy(call) for call in calls]

    # -- approval rows ----------------------------------------------------

    def create_approval(self, approval: Approval) -> Approval:
        with self._lock:
            for existing in self._approvals.values():
                if existing.tool_call_id == approval.tool_call_id:
                    raise ApprovalExists(
                        f"approval for tool call {approval.tool_call_id} already exists"
                    )
            stored = copy.deepcopy(approval)
            self._approvals[stored.id] = stored
            return copy.deepcopy(stored)

    def get_approval(self, approval_id: str) -> Approval | None:
        with self._lock:
            approval = self._approvals.get(approval_id)
            return copy.deepcopy(approval) if approval is not None else None

    def get_approval_by_tool_call(self, tool_call_id: str) -> Approval | None:
        with self._lock:
            for approval in self._approvals.values():
                if approval.tool_call_id == tool_call_id:
                    return copy.deepcopy(approval)
            return None

    def list_approvals(
        self, *, status: str | None = None, run_id: str | None = None
    ) -> list[Approval]:
        with self._lock:
            approvals = list(self._approvals.values())
            if status is not None:
                approvals = [
                    approval for approval in approvals if approval.status == status
                ]
            if run_id is not None:
                approvals = [
                    approval for approval in approvals if approval.run_id == run_id
                ]
            approvals.sort(key=lambda approval: (approval.expires_at, approval.id))
            return [copy.deepcopy(approval) for approval in approvals]

    def update_approval(self, approval_id: str, **changes: Any) -> Approval | None:
        with self._lock:
            approval = self._approvals.get(approval_id)
            if approval is None:
                return None
            allowed = {
                "status",
                "decision",
                "decided_by",
                "decision_reason",
                "decided_at",
                "expires_at",
                "used_at",
                "used_by_tool_call_id",
            }
            updated = replace(
                approval,
                **{key: value for key, value in changes.items() if key in allowed},
            )
            self._approvals[approval_id] = updated
            return copy.deepcopy(updated)

    def transition_approval(
        self,
        approval_id: str,
        *,
        expected_status: str,
        changes: dict[str, Any],
        expected_attempt_token: str | None = None,
    ) -> Approval | None:
        with self._lock:
            approval = self._approvals.get(approval_id)
            if approval is None or approval.status != expected_status:
                return None
            if (
                expected_attempt_token is not None
                and approval.attempt_token != expected_attempt_token
            ):
                return None
            allowed = {
                "status",
                "decision",
                "decided_by",
                "decision_reason",
                "decided_at",
                "expires_at",
                "used_at",
                "used_by_tool_call_id",
            }
            updated = replace(
                approval,
                **{key: value for key, value in changes.items() if key in allowed},
            )
            self._approvals[approval_id] = updated
            return copy.deepcopy(updated)

    def mark_approval_used(
        self,
        approval_id: str,
        *,
        attempt_token: str,
        tool_call_id: str,
        now: datetime,
    ) -> Approval | None:
        with self._lock:
            approval = self._approvals.get(approval_id)
            if (
                approval is None
                or approval.status != "approved"
                or approval.attempt_token != attempt_token
                or approval.tool_call_id != tool_call_id
                or approval.used_at is not None
                or approval.expires_at <= now
            ):
                return None
            updated = replace(
                approval, used_at=now, used_by_tool_call_id=tool_call_id
            )
            self._approvals[approval_id] = updated
            return copy.deepcopy(updated)

    def create_audit_event(self, event: AuditEvent) -> AuditEvent:
        with self._lock:
            stored = copy.deepcopy(event)
            self._audit_events[stored.id] = stored
            return copy.deepcopy(stored)

    def list_audit_events(self, *, run_id: str | None = None) -> list[AuditEvent]:
        with self._lock:
            events = list(self._audit_events.values())
            if run_id is not None:
                events = [event for event in events if event.run_id == run_id]
            events.sort(key=lambda event: (event.ts, event.id))
            return [copy.deepcopy(event) for event in events]

    def oldest_queued_at(self) -> datetime | None:
        with self._lock:
            queued = [
                r.created_at for r in self._runs.values() if r.status == RunStatus.QUEUED
            ]
        return min(queued) if queued else None

    def latest_running_heartbeat_at(self) -> datetime | None:
        with self._lock:
            heartbeats = [
                r.heartbeat_at
                for r in self._runs.values()
                if r.status == RunStatus.RUNNING and r.heartbeat_at is not None
            ]
        return max(heartbeats) if heartbeats else None

    def count_running(self) -> int:
        with self._lock:
            return sum(1 for r in self._runs.values() if r.status == RunStatus.RUNNING)

    def list_stale_running(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._lock:
            stale = [
                r
                for r in self._runs.values()
                if r.status == RunStatus.RUNNING
                and r.heartbeat_at is not None
                and r.heartbeat_at < cutoff
            ]
            stale.sort(key=lambda r: r.heartbeat_at or cutoff)
            return [_clone_run(r) for r in stale[:limit]]

    def list_queued_before(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._lock:
            queued = [
                r
                for r in self._runs.values()
                if r.status == RunStatus.QUEUED and r.available_at <= cutoff
            ]
            queued.sort(key=lambda r: (r.available_at, r.created_at, r.id))
            return [_clone_run(r) for r in queued[:limit]]

    def list_expired_leases(self, cutoff: datetime, limit: int = 100) -> list[Run]:
        with self._lock:
            expired = [
                r
                for r in self._runs.values()
                if r.status == RunStatus.RUNNING
                and r.lease_expires_at is not None
                and r.lease_expires_at < cutoff
            ]
            expired.sort(key=lambda r: (r.lease_expires_at, r.id))
            return [_clone_run(r) for r in expired[:limit]]

    def create_run(self, run: Run, events: Sequence[RunEvent]) -> Run:
        with self._lock:
            for existing in self._runs.values():
                if (
                    existing.agent_name == run.agent_name
                    and existing.idempotency_key == run.idempotency_key
                ):
                    raise IdempotencyKeyExists("duplicate (agent_name, idempotency_key)")
                if run.trigger_key is not None and existing.trigger_key == run.trigger_key:
                    raise TriggerKeyExists("duplicate trigger_key")
            stored = _clone_run(run)
            self._runs[stored.id] = stored
            self._events[stored.id] = [
                replace(copy.deepcopy(ev), seq=seq) for seq, ev in enumerate(events, start=1)
            ]
            return _clone_run(stored)

    def append_events(self, run_id: str, events: Sequence[RunEvent]) -> bool:
        with self._lock:
            if run_id not in self._runs:
                return False
            existing_events = self._events.setdefault(run_id, [])
            next_seq = max((e.seq or 0 for e in existing_events), default=0)
            for offset, event in enumerate(events, start=1):
                existing_events.append(replace(copy.deepcopy(event), seq=next_seq + offset))
            return True

    def guarded_update(
        self,
        run_id: str,
        *,
        expected_row_version: int,
        expected_status: RunStatus | str,
        changes: dict[str, Any],
        events: Sequence[RunEvent],
        now: datetime,
        bump_version: bool = True,
        extra_conditions: dict[str, Any] | None = None,
    ) -> Run | None:
        with self._lock:
            current = self._runs.get(run_id)
            if current is None:
                return None
            if str(current.status) != str(expected_status):
                return None
            if current.row_version != expected_row_version:
                return None
            for key, value in (extra_conditions or {}).items():
                if getattr(current, key) != value:
                    return None

            patch: dict[str, Any] = {}
            for key, value in changes.items():
                if key == "status":
                    value = value if isinstance(value, RunStatus) else RunStatus(value)
                patch[key] = value
            patch["updated_at"] = now
            if bump_version:
                patch["row_version"] = current.row_version + 1
            updated = replace(current, **patch)
            self._runs[run_id] = updated

            existing_events = self._events.setdefault(run_id, [])
            next_seq = max((e.seq or 0 for e in existing_events), default=0)
            for offset, event in enumerate(events, start=1):
                existing_events.append(replace(copy.deepcopy(event), seq=next_seq + offset))
            return _clone_run(updated)

    def heartbeat(
        self,
        run_id: str,
        attempt_token: str,
        *,
        now: datetime,
        lease_expires_at: datetime,
    ) -> bool:
        with self._lock:
            current = self._runs.get(run_id)
            if (
                current is None
                or current.status != RunStatus.RUNNING
                or current.attempt_token != attempt_token
            ):
                return False
            self._runs[run_id] = replace(
                current, heartbeat_at=now, lease_expires_at=lease_expires_at
            )
            return True
