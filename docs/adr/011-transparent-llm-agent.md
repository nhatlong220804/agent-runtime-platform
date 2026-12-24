# ADR 011 - Transparent LLM agent runner and live trace

| Field | Value |
|---|---|
| Status | accepted (M7 demo layer, 2026-12-24) |
| Date | 2026-12-24 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/007-transparent-llm-agent.md |

## Context

M1-M6 expose durable runs, persisted events, governed tool calls, policy decisions and
sanitised audit history, but there is no LLM agent loop or viewer that shows a prompt moving
through model calls, tool requests and a final answer. The demo needs to be legible to a
non-author without turning into a separate black-box service and without putting credentials
in the browser.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Call the model directly from the API and answer in the HTTP handler | least code for a simple chatbot | loses queue isolation, retries, recovery and worker ownership; tool path can bypass gateway | rejected |
| Run an external agent framework inside the sandbox | multi-turn features out of the box | hides tool decisions from ToolGateway/policy/audit and duplicates the platform | rejected |
| Add an OpenAI-compatible chat provider + `LlmAgentRunner` in the existing worker, tools through `ToolGateway`, trace events + `/agent` SSE viewer (chosen) | reuses durability, policy, audit, budget/limits scaffolding; trace is persisted and replayable | adds a new runner and console page; no LLM approval resume yet | chosen |
| Expose raw chain-of-thought | appears "transparent" | not reliably available from models, privacy/security risk | rejected; structured steps only |

## Decision

- Add `model/chat.py` (`OpenAICompatibleChatProvider`) using `MODEL_PROVIDER_URL`,
  `MODEL_PROVIDER_API_KEY`, `MODEL_PROVIDER_TIMEOUT_SECONDS`, `AGENT_MODEL` from worker env.
- Add `worker/llm_runner.py` (`LlmAgentRunner`, `AutoRunner`) and `RUNNER=llm|auto`.
- Advertise registered tool definitions and execute requested calls only through
  `ToolGateway.handle_tool_call`; append `agent.*`/`tool.*` trace events via
  `RunService.record_trace_event` and repository `append_events`.
- Add an MCP stdio demo server (`mcp/demo_server.py`) and idempotent seed script.
- Add console `/agent` page reading the existing SSE stream plus status polling.

## Consequences

Positive: prompt-to-answer flow is visible live, every tool call remains policy/audit
controlled, credentials stay in worker env, existing echo/sandbox/RAG flows are unchanged with
`RUNNER=auto`.

Negative / limits: no token streaming, no multi-turn threads, no LLM approval-resume flow, no
hard cost budget enforcement; the model call path bypasses `ModelGateway` pricing/budget; demo
policy rules allow both demo tools by default. Provider key is user-supplied and must be
rotated if exposed.

## Spec vs reality

- Implemented: OpenAI-compatible tool calling, bounded loop, gateway routing, trace events,
  demo MCP tools + seed, `/agent` page, SSE + polling, unit/API/Vitest/Playwright coverage.
- Verified live: prompt submitted from `/agent` on the compose stack with the configured
  provider and model `gpt-6.2-sol`, tool calls recorded in tool-call history and audit query.
- Not implemented (honest gaps): LLM approval resume, token streaming, persistent threads,
  model-call budget enforcement in the LLM loop.
