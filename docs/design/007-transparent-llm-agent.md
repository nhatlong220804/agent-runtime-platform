# 007 - Transparent LLM Agent Demo (M7)

| Field | Value |
|---|---|
| Author | Nguyen Hong Nhat Long |
| Date | 2026-12-24 |
| Status | complete (M7) - demo layer only, not production-ready |
| Milestone | [M7](../milestones/M7-transparent-agent.md) |
| Related ADR | [011](../adr/011-transparent-llm-agent.md) |

## 1. Problem and why now

M1-M6 prove durable runs, sandboxing, policy/approvals, observability, version diff and
delivery. The API/console expose persisted events and sanitised tool summaries, but there was
no visible **LLM agent loop**: a prompt typed by a user, each model call, each tool request
and result passing through the ToolGateway, and a final answer shown as it happens. M7 adds
that wake layer as a demo on top of the existing runtime instead of a black-box sidecar.

## 2. Goals / non-goals

- Goal: accept a prompt (`AgentInput`) on `POST /runs` and run it on the existing worker.
- Goal: call an OpenAI-compatible `/chat/completions` model with native `tools` and
  `tool_calls`; provider URL/model/key come from worker environment only.
- Goal: route every model-requested tool call through the existing `ToolGateway`
  (registration lookup, input schema validation, policy, audit, rate limit, timeout).
- Goal: persist and display a structured trace (`agent.*`, `tool.*`) with the final answer,
  token usage, step count and tool-call count.
- Goal: a console `/agent` page with prompt form, live SSE trace, final answer, and run link.
- Non-goal: production readiness, multi-tenant auth, hidden chain-of-thought, token streaming,
  multi-turn thread persistence, LLM approval-resume loop, cost budget enforcement.

## 3. Design

- **Chat provider** (`model/chat.py`): `OpenAICompatibleChatProvider` posts
  `{model, messages, tools?, tool_choice, max_tokens?}` to `{MODEL_PROVIDER_URL}/chat/completions`
  and parses text, native `tool_calls` (JSON object arguments) and usage. Errors are
  `ChatProviderError` with only HTTP status / generic text; the API key is never logged or
  included in errors. `default_chat_provider(settings)` returns `None` when the URL is empty.
- **Runner** (`worker/llm_runner.py`): `LlmAgentRunner` builds a system + user message,
  advertises registered tool definitions (latest version per name, input schema from the
  registry), then loops up to `max_steps` (default 5, range 1..8):
  model call -> if `tool_calls`, execute each through `gateway.handle_tool_call` with a
  monotonic tool step -> append `assistant` tool-call message and `tool` result messages ->
  repeat; when the model returns text only, return
  `{answer, model, steps, tool_calls, usage}`.
- **Trace events**: `agent.model_call`, `agent.model_response`, `tool.requested`,
  `tool.result`, `agent.answer` are appended via `RunService.record_trace_event` /
  `repository.append_events` without changing run status. Previews are truncated and redacted
  with `observability.logs.redact_text`; provider keys are not present in any event.
- **Runner selection**: `RUNNER=llm` forces the LLM runner; `RUNNER=auto` dispatches inputs
  containing `prompt` to the LLM runner and legacy inputs to `EchoRunner` so existing smoke
  flows keep working. Compose sets `RUNNER=auto` with model env passthrough.
- **Demo tools** (`mcp/demo_server.py`): real MCP stdio server exposing deterministic read-only
  `search_policy(query, k)` over a built-in policy corpus and `query_sql(sql)` over an
  in-memory demo ledger. `scripts/seed_agent_demo.py` registers the server, pings/discovers
  tools and creates allow policy rules (idempotent).
- **Console** (`/agent`): prompt textarea, max-steps select, example prompt, Run button ->
  `POST /runs` with `Idempotency-Key` -> reads the existing SSE stream
  (`GET /runs/{id}/events/stream`) via fetch streaming and polls run status until terminal.
  Renders ordered trace cards (model step, requested tools, tokens, tool arguments/results
  preview, policy effect + rule id, latency, audit id) and the final answer block with model,
  steps, tool calls and token usage. All model/tool text renders as React text nodes.

## 4. Limits and honest labels

- M7 is a **demo layer**: no token streaming, no persistent multi-turn threads, and no LLM
  tool-approval resume. If an LLM-requested tool evaluates to `require_approval`, the gateway
  blocks the run and the console shows the pending state; resuming with the LLM runner is not
  wired.
- Usage is recorded from provider responses (`prompt_tokens` / `completion_tokens`) and
  aggregated in output/events, but there is no hard per-run cost budget enforcement in this
  loop; it is bounded by `max_steps`, tool rate limits and the provider timeout.
- Live model output is untrusted text. Trace cards show observable steps and policy decisions,
  never private chain-of-thought.
- The model provider API key is supplied only via the worker environment
  (`MODEL_PROVIDER_API_KEY`), never committed, logged, returned in API responses or events.

## 5. Spec vs reality

| Area | Spec | Implemented / measured |
|---|---|---|
| Prompt input | `AgentInput {prompt, max_steps}` validated on `POST /runs` | Implemented; extra fields and blank prompts return 422 (API tests). |
| Model calls | OpenAI-compatible chat with native tools, env-only key | Implemented (`model/chat.py`); unit tests with mock transport; live call to configured provider verified. |
| Tool path | Tools only via `ToolGateway` registry/policy/audit | Implemented; unit test asserts policy rule, audit and tool-call record; live demo seeded allow rules and produced audit rows. |
| Trace visibility | Persisted structured events, live console | `agent.*` / `tool.*` events persisted; `/agent` consumes SSE plus status polling and shows cards + final answer. |
| Run detail link | Trace visually inspectable | `/agent` shows full trace; `/runs/:id` remains the existing API/event/tool-call view (does not render run output). |
| Approval resume | Not in scope for LLM runner | Not implemented; blocked state is labelled in the console. |
| Budget/limits | Steps/tool limits bounded | `max_steps` 1..8, tool timeout/rate limits apply; cost budget enforcement not implemented. |
