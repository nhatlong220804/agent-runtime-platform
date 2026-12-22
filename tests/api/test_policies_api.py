from __future__ import annotations

import uuid

import pytest


def _create_policy(env, **overrides):
    payload = {
        "scope": {"tool": "search_policy", "version": "1.0.0"},
        "effect": "allow",
        "conditions": {},
        "priority": 100,
        "enabled": True,
        "actor": "alice",
    }
    payload.update(overrides)
    return env.client.post("/policies", json=payload)


def test_create_policy_rule_returns_versioned_rule(env):
    response = _create_policy(
        env,
        conditions={"arg_keys": ["query"], "arg_max_length": {"query": 20}},
        effect="require_approval",
    )
    assert response.status_code == 201, response.text
    body = response.json()
    uuid.UUID(body["id"])
    assert body["rule_version"] == 1
    assert body["tool_name"] == "search_policy"
    assert body["tool_version"] == "1.0.0"
    assert body["effect"] == "require_approval"
    assert body["conditions"] == {"arg_keys": ["query"], "arg_max_length": {"query": 20}}
    assert body["priority"] == 100
    assert body["enabled"] is True
    assert body["created_by"] == "alice"
    assert body["created_at"].endswith("Z")

    omitted = {
        "scope": {"tool": "query_sql"},
        "effect": "deny",
        "priority": 10,
    }
    default_actor = env.client.post("/policies", json=omitted)
    assert default_actor.status_code == 201, default_actor.text
    default_body = default_actor.json()
    assert default_body["created_by"] == "admin"
    assert default_body["tool_version"] is None
    assert default_body["conditions"] == {}
    assert default_body["enabled"] is True
    assert default_body["rule_version"] == 1


@pytest.mark.parametrize(
    "payload",
    [
        {"scope": {"tool": " "}, "effect": "allow", "priority": 1},
        {"scope": {"tool": "search_policy", "version": " "}, "effect": "allow", "priority": 1},
        {"scope": {"tool": "search_policy"}, "effect": "bogus", "priority": 1},
        {
            "scope": {"tool": "search_policy"},
            "effect": "allow",
            "priority": 1,
            "conditions": {"unknown": 1},
        },
        {
            "scope": {"tool": "search_policy"},
            "effect": "allow",
            "priority": 1,
            "conditions": {"arg_keys": "query"},
        },
        {"scope": {"tool": "search_policy"}, "effect": "allow", "priority": -1_000_001},
        {"scope": {"tool": "search_policy"}, "effect": "allow", "priority": 1, "actor": " "},
        {"scope": {"tool": "search_policy"}, "effect": "allow", "priority": 1, "extra": True},
        {"scope": {"tool": "search_policy", "extra": "x"}, "effect": "allow", "priority": 1},
        {"effect": "allow", "priority": 1},
    ],
)
def test_create_policy_rule_validates_request(env, payload):
    response = env.client.post("/policies", json=payload)
    assert response.status_code == 422, response.text


def test_patch_policy_rule_supersedes_with_new_version_and_handles_unknown(env):
    created = _create_policy(env, actor="alice").json()

    disabled = env.client.patch(
        f"/policies/{created['id']}", json={"enabled": False, "actor": "ops"}
    )
    assert disabled.status_code == 200, disabled.text
    disabled_body = disabled.json()
    assert disabled_body["id"] != created["id"]
    assert disabled_body["rule_version"] == 2
    assert disabled_body["enabled"] is False
    assert disabled_body["created_by"] == "ops"
    assert disabled_body["effect"] == "allow" and disabled_body["priority"] == 100
    old = env.repo.get_policy_rule(created["id"])
    assert old is not None and old.enabled is False
    assert env.repo.list_policy_rules(enabled=True, tool_name="search_policy") == []

    # Repeating an identical patch is idempotent and does not mint a version.
    repeat = env.client.patch(
        f"/policies/{disabled_body['id']}", json={"enabled": False, "actor": "ops"}
    )
    assert repeat.status_code == 200
    assert repeat.json()["id"] == disabled_body["id"]
    assert repeat.json()["rule_version"] == 2
    assert len(env.repo.list_policy_rules(tool_name="search_policy")) == 2

    changed = env.client.patch(
        f"/policies/{disabled_body['id']}",
        json={
            "enabled": True,
            "effect": "deny",
            "conditions": {"risk_class": "read_only"},
            "priority": 250,
            "actor": "bob",
        },
    )
    assert changed.status_code == 200, changed.text
    changed_body = changed.json()
    assert changed_body["id"] not in (created["id"], disabled_body["id"])
    assert changed_body["rule_version"] == 3
    assert changed_body["enabled"] is True
    assert changed_body["effect"] == "deny"
    assert changed_body["priority"] == 250
    assert changed_body["conditions"] == {"risk_class": "read_only"}
    assert changed_body["created_by"] == "bob"

    missing = env.client.patch(f"/policies/{uuid.uuid4()}", json={"enabled": True})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "policy_rule_not_found"

    for bad in (
        {"effect": "bogus"},
        {"conditions": {"unknown": 1}},
        {"priority": 1_000_001},
        {"actor": ""},
        {"extra": 1},
    ):
        response = env.client.patch(f"/policies/{changed_body['id']}", json=bad)
        assert response.status_code == 422, (bad, response.text)
