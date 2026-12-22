from __future__ import annotations

import copy
import uuid
from datetime import UTC, datetime

import pytest

from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.errors import InvalidRequest, PolicyRuleNotFound
from agent_platform.policy.contracts import PolicyRule
from agent_platform.policy.enums import PolicyEffect, ReasonCode
from agent_platform.policy.service import PolicyService


class _BrokenPolicyRepo(InMemoryRepository):
    def list_policy_rules(self, *, enabled=None, tool_name=None):
        raise RuntimeError("policy backend down: secret=do-not-leak")


def _service(repo=None):
    clock = FakeClock()
    repository = repo if repo is not None else InMemoryRepository()
    return repository, PolicyService(repository, clock)


def _rule(rule_id: str, *, effect: str, conditions=None) -> PolicyRule:
    return PolicyRule(
        id=rule_id,
        rule_version=1,
        tool_name="search_policy",
        tool_version="1.0.0",
        effect=effect,
        conditions={} if conditions is None else conditions,
        priority=100,
        enabled=True,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
        created_by="admin",
    )


def test_policy_service_evaluate_fails_closed_when_repository_raises():
    repo = _BrokenPolicyRepo()
    service = PolicyService(repo, FakeClock())
    decision = service.evaluate(
        tool_name="search_policy",
        tool_version="1.0.0",
        arguments={"query": "late fee"},
        risk_class="read_only",
    )
    assert decision.effect is PolicyEffect.DENY
    assert decision.reason_code is ReasonCode.POLICY_UNAVAILABLE
    assert decision.rule_id is None and decision.rule_version is None


def test_policy_service_evaluate_fails_closed_on_malformed_rule():
    repo, service = _service()
    repo.create_policy_rule(
        _rule("bad-conditions", effect="allow", conditions={"query_prefix": "late"})
    )
    decision = service.evaluate(
        tool_name="search_policy",
        tool_version="1.0.0",
        arguments={"query": "late fee"},
        risk_class="read_only",
    )
    assert decision.effect is PolicyEffect.DENY
    assert decision.reason_code is ReasonCode.POLICY_UNAVAILABLE
    assert decision.rule_id is None

    repo2, service2 = _service()
    repo2.create_policy_rule(_rule("bad-effect", effect="allow_all"))
    broken = service2.evaluate(
        tool_name="search_policy",
        tool_version="1.0.0",
        arguments={},
        risk_class="read_only",
    )
    assert broken.effect is PolicyEffect.DENY
    assert broken.reason_code is ReasonCode.POLICY_UNAVAILABLE


def test_policy_service_creates_and_versions_rules_without_rewriting_history():
    repo, service = _service()
    first = service.create_rule(
        tool_name="search_policy",
        tool_version="1.0.0",
        effect="allow",
        conditions={"arg_max_length": {"query": 100}},
        priority=100,
        enabled=True,
        actor="alice",
    )
    assert first.rule_version == 1
    assert first.created_by == "alice"
    assert first.created_at == FakeClock().now()

    second_scope = service.create_rule(
        tool_name="search_policy",
        tool_version="1.0.0",
        effect="deny",
        conditions={},
        priority=50,
        enabled=True,
        actor="alice",
    )
    assert second_scope.rule_version == 2

    other_version = service.create_rule(
        tool_name="search_policy",
        tool_version="2.0.0",
        effect="allow",
        conditions={},
        priority=100,
        enabled=True,
        actor="alice",
    )
    assert other_version.rule_version == 1

    updated = service.update_rule(
        first.id,
        effect="deny",
        conditions={},
        priority=200,
        actor="bob",
    )
    assert updated.id != first.id
    assert updated.rule_version == 3
    assert updated.effect == "deny" and updated.priority == 200
    assert updated.created_by == "bob"
    assert updated.conditions == {}
    old = repo.get_policy_rule(first.id)
    assert old is not None
    assert old.enabled is False
    assert old.effect == "allow" and old.priority == 100 and old.rule_version == 1

    unchanged = service.update_rule(updated.id, priority=200, actor="bob")
    assert unchanged == updated
    assert len(repo.list_policy_rules(tool_name="search_policy")) == 4

    decision = service.evaluate(
        tool_name="search_policy",
        tool_version="1.0.0",
        arguments={"query": "late fee"},
        risk_class="read_only",
    )
    assert decision.effect is PolicyEffect.DENY
    assert decision.rule_id == updated.id
    assert decision.rule_version == 3


def test_policy_service_disable_supersedes_with_new_version_and_validates_input():
    repo, service = _service()
    created = service.create_rule(
        tool_name="search_policy",
        tool_version=None,
        effect="allow",
        conditions={},
        priority=100,
        enabled=True,
        actor="alice",
    )
    disabled = service.update_rule(created.id, enabled=False, actor="ops")
    assert disabled.id != created.id
    assert disabled.rule_version == 2
    assert disabled.enabled is False
    assert disabled.created_by == "ops"
    assert repo.list_policy_rules(enabled=True, tool_name="search_policy") == []

    decision = service.evaluate(
        tool_name="search_policy",
        tool_version="1.0.0",
        arguments={},
        risk_class="read_only",
    )
    assert decision.effect is PolicyEffect.DENY
    assert decision.reason_code is ReasonCode.TOOL_NOT_ALLOWED

    with pytest.raises(PolicyRuleNotFound):
        service.update_rule(str(uuid.uuid4()), enabled=True, actor="ops")

    for kwargs in (
        {"tool_name": " ", "tool_version": None, "effect": "allow"},
        {"tool_name": "search_policy", "tool_version": "", "effect": "allow"},
        {"tool_name": "search_policy", "tool_version": None, "effect": "bogus"},
        {
            "tool_name": "search_policy",
            "tool_version": None,
            "effect": "allow",
            "conditions": {"unknown": 1},
        },
        {
            "tool_name": "search_policy",
            "tool_version": None,
            "effect": "allow",
            "priority": True,
        },
    ):
        payload = {
            "tool_name": "search_policy",
            "tool_version": None,
            "effect": "allow",
            "conditions": {},
            "priority": 100,
            "enabled": True,
            "actor": "alice",
        }
        payload.update(kwargs)
        with pytest.raises(InvalidRequest):
            service.create_rule(**payload)

    with pytest.raises(InvalidRequest):
        service.update_rule(created.id, effect="bogus", actor="ops")
    with pytest.raises(InvalidRequest):
        service.update_rule(created.id, conditions={"unknown": 1}, actor="ops")

    # Conditions returned by the service are defensive copies.
    repo2, service2 = _service()
    created2 = service2.create_rule(
        tool_name="search_policy",
        tool_version=None,
        effect="allow",
        conditions={"arg_keys": ["query"]},
        priority=100,
        enabled=True,
        actor="alice",
    )
    stored = repo2.get_policy_rule(created2.id)
    assert stored is not None
    assert stored.conditions == {"arg_keys": ["query"]}
    assert copy.deepcopy(stored.conditions) == {"arg_keys": ["query"]}
