from __future__ import annotations


def test_post_runs_accepts_agent_prompt_input(env):
    response = env.client.post(
        "/runs",
        headers={"Idempotency-Key": "agent-input-api-1"},
        json={
            "agent_name": "agent-demo",
            "agent_version": "m7",
            "input": {"prompt": "Explain the late fee policy", "max_steps": 3},
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["input"] == {"prompt": "Explain the late fee policy", "max_steps": 3}
    assert body["status"] == "queued"


def test_post_runs_rejects_blank_prompt_or_too_many_steps(env):
    for index, payload in enumerate(
        [
            {"prompt": "   "},
            {"prompt": "ok", "max_steps": 0},
            {"prompt": "ok", "max_steps": 9},
            {"prompt": "ok", "extra": "nope"},
        ]
    ):
        response = env.client.post(
            "/runs",
            headers={"Idempotency-Key": f"agent-input-api-bad-{index}"},
            json={"agent_name": "agent-demo", "agent_version": "m7", "input": payload},
        )
        assert response.status_code == 422, (payload, response.text)
