from __future__ import annotations

import uuid
from datetime import UTC, datetime

from agent_platform.mcp.adapters.fake import FakeToolAdapter
from agent_platform.mcp.contracts import McpServer, ToolDefinition
from agent_platform.mcp.gateway import ToolGateway
from agent_platform.model.chat import ChatResponse, ToolCallSpec
from agent_platform.policy.service import PolicyService
from agent_platform.service.runs import RunService
from agent_platform.worker.llm_runner import LlmAgentRunner
from agent_platform.worker.worker import Worker

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
    "additionalProperties": False,
}
SERVER_ID = "00000000-0000-4000-8000-000000000001"


class FakeChat:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def chat(self, *, model, messages, tools, max_tokens=None):
        self.calls.append(
            {
                "model": model,
                "messages": list(messages),
                "tools": list(tools),
                "max_tokens": max_tokens,
            }
        )
        if not self.responses:
            raise AssertionError("unexpected extra model call")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _seed_tool(repo, clock, *, name="search_policy"):
    server = McpServer(
        id=SERVER_ID,
        name="demo-tools",
        transport="stdio",
        endpoint="python -m demo",
        version="1.0.0",
        env_refs=[],
        description="demo",
        health="unknown",
        health_checked_at=None,
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    repo.create_mcp_server(server)
    repo.create_tool_definition(
        ToolDefinition(
            id=str(uuid.uuid4()),
            server_id=SERVER_ID,
            name=name,
            version="1.0.0",
            input_schema=SEARCH_SCHEMA,
            output_schema={"type": "object"},
            schema_hash="a" * 64,
            risk_class="read_only",
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )
    )
    PolicyService(repo, clock=clock).create_rule(
        tool_name=name,
        tool_version=None,
        effect="allow",
        conditions={},
        priority=10,
        actor="test",
        enabled=True,
    )


def _build_runner(env, responses):
    adapter = FakeToolAdapter()
    adapter.add_tool(
        "search_policy",
        lambda arguments: {"items": [{"text": "late fee is 5%"}]},
        input_schema=SEARCH_SCHEMA,
        output_schema={"type": "object"},
        risk_class="read_only",
    )
    _seed_tool(env.repo, env.clock)
    gateway = ToolGateway(
        env.repo,
        adapter,
        clock=env.clock,
        policy_service=PolicyService(env.repo, clock=env.clock),
        run_service=RunService(env.repo, env.clock, env.settings),
    )
    fake = FakeChat(responses)
    runner = LlmAgentRunner(env.settings, gateway=gateway, chat_provider=fake)
    return runner, fake, gateway


def test_llm_agent_loop_calls_tool_through_gateway_and_persists_trace(env):
    env.settings = env.settings.__class__(**{**env.settings.__dict__, "runner": "llm"})
    runner, fake, _gateway = _build_runner(
        env,
        [
            ChatResponse(
                text=None,
                tool_calls=[
                    ToolCallSpec(
                        id="call_1",
                        name="search_policy",
                        arguments={"query": "late fee"},
                        raw_arguments='{"query": "late fee"}',
                    )
                ],
                prompt_tokens=11,
                completion_tokens=3,
                model="m",
            ),
            ChatResponse(
                text="The late fee is 5%.",
                tool_calls=[],
                prompt_tokens=20,
                completion_tokens=6,
                model="m",
            ),
        ],
    )
    run = env.service.create_run(
        agent_name="agent-demo",
        agent_version="m7",
        input={"prompt": "What is the late fee?"},
        idempotency_key="llm-loop-test-1",
        timeout_seconds=30,
        max_attempts=1,
    ).run
    worker = Worker(env.repo, env.clock, env.settings, runner=runner)
    outcome = worker.process_run(run.id)
    assert outcome.outcome == "succeeded"
    final = env.repo.get_run(run.id)
    assert final is not None
    assert final.status.value == "succeeded"
    assert final.output is not None
    assert final.output["answer"] == "The late fee is 5%."
    assert final.output["steps"] == 2
    assert final.output["tool_calls"] == 1
    assert final.output["usage"] == {"prompt_tokens": 31, "completion_tokens": 9}

    # First call advertised the registered gateway tool schema.
    assert fake.calls[0]["tools"][0]["function"]["name"] == "search_policy"
    assert fake.calls[0]["messages"][-1].role == "user"
    # Second call includes the assistant tool call and tool result messages.
    roles = [message.role for message in fake.calls[1]["messages"]]
    assert "assistant" in roles and "tool" in roles
    tool_message = [m for m in fake.calls[1]["messages"] if m.role == "tool"][0]
    assert "late fee is 5%" in (tool_message.content or "")

    events, _ = env.repo.list_events(run.id, limit=100)
    event_types = [event.type for event in events]
    for expected in (
        "run.created",
        "run.queued",
        "run.started",
        "agent.model_call",
        "agent.model_response",
        "tool.requested",
        "tool.result",
        "agent.answer",
        "run.succeeded",
    ):
        assert expected in event_types, event_types
    assert event_types.index("agent.model_response") < event_types.index("tool.result")
    has_sensitive = any(
        "Authorization" in str(e.details) or "secret-key" in str(e.details) for e in events
    )
    assert not has_sensitive
    calls = env.repo.list_tool_calls(run_id=run.id)
    assert len(calls) == 1
    assert calls[0].tool_name == "search_policy"
    assert calls[0].status == "succeeded"


def test_llm_agent_provider_error_ends_run_failed_without_leaking_details(env):
    env.settings = env.settings.__class__(**{**env.settings.__dict__, "runner": "llm"})
    runner, fake, _gateway = _build_runner(
        env, [RuntimeError("provider exploded secret-key")]
    )
    run = env.service.create_run(
        agent_name="agent-demo",
        agent_version="m7",
        input={"prompt": "Hello"},
        idempotency_key="llm-loop-test-2",
        timeout_seconds=30,
        max_attempts=1,
    ).run
    worker = Worker(env.repo, env.clock, env.settings, runner=runner)
    outcome = worker.process_run(run.id)
    assert outcome.outcome == "failed"
    final = env.repo.get_run(run.id)
    assert final.status.value == "failed"
    assert final.error_code == "model_provider_error"
    assert "secret-key" not in (final.error_message or "")
    assert len(fake.calls) == 1


def test_llm_agent_max_steps_returns_clear_failure(env):
    env.settings = env.settings.__class__(**{**env.settings.__dict__, "runner": "llm"})
    tool_turn = ChatResponse(
        text=None,
        tool_calls=[
            ToolCallSpec(
                id="c",
                name="search_policy",
                arguments={"query": "x"},
                raw_arguments='{"query":"x"}',
            )
        ],
        prompt_tokens=5,
        completion_tokens=2,
        model="m",
    )
    runner, fake, _ = _build_runner(env, [tool_turn, tool_turn])
    run = env.service.create_run(
        agent_name="agent-demo",
        agent_version="m7",
        input={"prompt": "loop forever", "max_steps": 2},
        idempotency_key="llm-loop-test-3",
        timeout_seconds=30,
        max_attempts=1,
    ).run
    worker = Worker(env.repo, env.clock, env.settings, runner=runner)
    outcome = worker.process_run(run.id)
    assert outcome.outcome == "failed"
    final = env.repo.get_run(run.id)
    assert final.error_code == "agent_max_steps"


def test_worker_auto_runner_dispatches_prompt_to_llm_and_message_to_echo(env):
    env.settings = env.settings.__class__(
        **{
            **env.settings.__dict__,
            "runner": "auto",
            "model_provider_url": "",
            "model_provider_api_key": "",
        }
    )
    echo_run = env.service.create_run(
        agent_name="echo",
        agent_version="v1",
        input={"message": "hello"},
        idempotency_key="auto-echo-test",
        timeout_seconds=30,
        max_attempts=1,
    ).run
    worker = Worker(env.repo, env.clock, env.settings)
    assert worker.process_run(echo_run.id).outcome == "succeeded"

    prompt_run = env.service.create_run(
        agent_name="agent-demo",
        agent_version="m7",
        input={"prompt": "hello model"},
        idempotency_key="auto-llm-test",
        timeout_seconds=30,
        max_attempts=1,
    ).run
    assert worker.process_run(prompt_run.id).outcome == "failed"
    failed = env.repo.get_run(prompt_run.id)
    assert failed is not None
    assert failed.error_code == "model_provider_not_configured"
