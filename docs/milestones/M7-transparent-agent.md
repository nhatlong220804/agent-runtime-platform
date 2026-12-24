# M7 - Transparent LLM Agent Demo

| Field | Value |
|---|---|
| Milestone | M7 (demo layer, unreleased) |
| Status | complete - 5/5 slices done (2026-12-25); not production-ready |
| Design | [Design 007](../design/007-transparent-llm-agent.md) |
| ADR | [ADR 011](../adr/011-transparent-llm-agent.md) |
| Evidence | [reports/m7-agent-demo.md](../../reports/m7-agent-demo.md) |
| Deliverable | Type a prompt in the console `/agent` page, watch the model call tools through policy/audit, then read the final answer with a live structured trace |

## Slices

- [x] **M7-T01 Chat provider:** OpenAI-compatible `/chat/completions` with native tool calling
  and usage, env-only key, deterministic transport tests (`model/chat.py`).
- [x] **M7-T02 Agent runner:** `LlmAgentRunner` bounded loop through `ToolGateway`, trace events
  persisted (`append_events` / `RunService.record_trace_event`), `AgentInput` on `POST /runs`,
  `RUNNER=auto|llm`, compose worker env passthrough.
- [x] **M7-T03 Demo tools + seed:** MCP stdio server (`search_policy`, `query_sql` v1.1.0),
  idempotent seed script registering server/tools and allow policy rules.
- [x] **M7-T04 Console `/agent`:** prompt form, live SSE trace, final answer, token usage, run
  link; Vitest + Playwright/axe.
- [x] **M7-T05 Live verification + docs:** live provider demo on compose stack, headed
  Playwright screenshots in git-ignored `reports/local/live_demo/m7/`, report, README,
  CHANGELOG `[Unreleased]`, STATUS, TASK_BOARD, sessions, design_notes; CI via `main` push.

## Acceptance gate

- [x] prompt in `/agent` reaches worker, calls model API with `gpt-6.2-sol` (deterministic fake
      provider in tests; live run succeeded)
- [x] tool calls go through ToolGateway and appear as persisted trace + audit/history
      (live run: 2 tool calls succeeded, policy allow, 2 audit rows)
- [x] final answer rendered as text with live events visible over SSE
      (headed Playwright run: 13 trace events, final answer + usage block)
- [x] existing echo smoke and all previous suites remain green
      (670 non-integration / 87 integration / 49 Vitest / 25 Playwright)
- [x] provider API key never present in repo, logs, events or responses
      (env-only; tests assert no key in errors/events; tracked files contain no key)

## Limits

Token streaming, multi-turn thread persistence, LLM approval-resume and hard model-call budget
enforcement are not implemented. Live tool calls spawn a short-lived stdio server each time.
