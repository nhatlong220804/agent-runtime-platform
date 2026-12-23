from __future__ import annotations

import uuid


def _new_run(env):
    return env.service.create_run(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "budget endpoint"},
        idempotency_key=f"budget-api-{uuid.uuid4().hex[:10]}",
        timeout_seconds=30,
        max_attempts=3,
    ).run


def test_budget_endpoint_returns_defaults_updates_and_404_for_unknown_run(env):
    run = _new_run(env)
    response = env.client.get(f"/runs/{run.id}/budget")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        "run_id": run.id,
        "tokens_in_limit": 8000,
        "tokens_out_limit": 4000,
        "cost_limit_usd": "0.000000",
        "tokens_in_used": 0,
        "tokens_out_used": 0,
        "cost_used_usd": "0.000000",
        "overruns": 0,
        "tokens_in_remaining": 8000,
        "tokens_out_remaining": 4000,
        "cost_remaining_usd": "0.000000",
        "tokens_in_exceeded": False,
        "tokens_out_exceeded": False,
        "cost_exceeded": False,
    }
    assert env.repo.get_run_budget(run.id) is not None

    env.app.state.budget_service.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=9000,
        completion_tokens=10,
        outcome="succeeded",
    )
    updated = env.client.get(f"/runs/{run.id}/budget").json()
    assert updated["tokens_in_limit"] == 8000
    assert updated["tokens_in_used"] == 9000
    assert updated["tokens_in_remaining"] == 0
    assert updated["tokens_out_used"] == 10
    assert updated["tokens_out_remaining"] == 3990
    assert updated["cost_limit_usd"] == "0.000000"
    assert updated["cost_used_usd"] == "0.000000"
    assert updated["cost_remaining_usd"] == "0.000000"
    assert updated["overruns"] == 1
    assert updated["tokens_in_exceeded"] is True
    assert updated["tokens_out_exceeded"] is False
    assert updated["cost_exceeded"] is False

    # Unknown provider usage leaves budget counters and overruns unchanged.
    env.app.state.budget_service.record_usage(
        run.id,
        attempt_token=str(uuid.uuid4()),
        provider="fake",
        model="echo",
        prompt_tokens=None,
        completion_tokens=None,
        outcome="tokens_unknown",
    )
    same = env.client.get(f"/runs/{run.id}/budget").json()
    assert same == updated

    missing = env.client.get(f"/runs/{uuid.uuid4()}/budget")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "run_not_found"
