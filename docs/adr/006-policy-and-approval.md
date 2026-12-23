# ADR 006 — Deterministic Tool Policy, Attempt-Bound Approvals and Budgets

| Field | Value |
|---|---|
| Status | accepted (M4-T17, 2026-12-23) |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/004-mcp-gateway-policy.md |

## Context

M4 lets agents call MCP tools such as `search_policy` and `query_sql`. Without a single
enforcement path, a tool call could be unauthorised, unbounded in time or cost, or unauditable.
Requirements: deterministic, testable decisions; deny-by-default; approvals that survive retries
without becoming reusable; budgets with honest accounting.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Direct MCP calls from the agent | simplest | no central policy/approval/audit/budget; unsafe | rejected |
| Prompt-only rules ("please do not call write tools") | easy to write | model mistake or prompt injection bypasses; not auditable | rejected |
| LLM as policy judge | flexible natural language | non-deterministic, prompt-injectable, a second model cost; cannot be the security boundary | rejected |
| Deterministic rule table + fixed evaluation order (chosen) | testable matrix, reason codes, single transaction domain | rules must be maintained, ordered and versioned | chosen |
| Separate policy microservice | decoupled | new hop and failure mode without a demonstrated need at this scale | rejected |
| Approval = boolean on run | trivial | reusable across attempts, no actor/reason/expiry, no audit | rejected |
| Approval bound to (run, attempt_token, tool_call) (chosen) | one-time, attributable, stale-safe | slightly more schema and resume logic | chosen |
| Budget only after the call | simple accounting | runaway loops burn budget before stopping | rejected; pre-check + cap + post-accounting |

## Decision

- **Gateway is the only invoke path.** Workers call the tool gateway; no worker module imports an
  MCP client directly. Unregistered tools are denied.
- **Policy evaluation order is fixed** (schema → ownership → allow/deny/require_approval →
  approval validity → budgets → invoke → validate result → audit). First matching rule decides;
  `deny` beats `allow` at equal priority; policy service error **fails closed**.
- **Approvals** are rows keyed to `(run_id, attempt_token, tool_call_id)` with `expires_at`
  (default 24 h), one-time decision (`pending → approved|denied`), `used_at` guard, and a
  `stale` status when the run's attempt token no longer matches. Approving a blocked run enqueues
  a resume job that re-enters the same attempt at the persisted step cursor.
- **Budgets** are per run: token limits, output token cap, cost limit, tool call timeout and
  result size caps. Pre-call checks where the provider allows; any post-response overrun is
  recorded as an overrun, never hidden. Cost rows carry `pricing_version`. Unknown usage is
  written with `tokens_unknown=true` and null cost, never zero.
- **Tool results are untrusted data**: validated as a typed envelope, truncated, redacted, never
  interpreted as policy or instructions.

## Consequences

- Positive: a reviewable test matrix maps every threat to an expected reason code; every decision
  is auditable; approvals cannot be reused across attempts.
- Negative (accepted trade-off): paused runs need a step cursor and resume path in the agent
  driver; blocked runs do not hold a worker slot.
- Negative: the gateway adds one hop of latency per tool call; policy evaluation is measured.
- Harder later: cross-run rate limits or team-level budgets would need a shared quota service;
  multi-turn approvals (approve N calls) are deliberately not supported.

## Revisit trigger

Reopen if a workload needs more than per-call/per-run budgets, if approval frequency makes the
single-call gate a bottleneck, or if a second security boundary (e.g., network policy) requires
a different failure mode.

## Spec vs reality

Accepted at M4-T17 after 17/17 tasks and M4 gate 7/7; evidence is in
`reports/policy_adversarial.md`, `reports/model_cost.md` and `reports/m4-audit_sample.md`.

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| Gateway is the only invoke path; workers ask the gateway; no direct MCP client in workers | Matches: `ToolGateway` is the single call path; `ToolCallingRunner` calls it; app/worker wiring owns adapters; matrix rows assert deny before provider call | No behavioural change; verified by `tests/adversarial/` and gateway/API/PG suites | 006 |
| Fixed deterministic policy order, deny-by-default, fail closed | Matches: locked 10-stage order, 15-row truth-table tests, validated condition subset, versioned admin API, `policy_unavailable` fail-closed; decision latency p50 0.0162 ms / p95 0.0200 ms | No change; measured in `reports/policy_adversarial.md` | 006 |
| Approvals bound to `(run_id, attempt_token, tool_call_id)`, one-time, expiring, stale-safe | Matches: guarded `decide`, `used_at` consume guard, lazy expiry/stale sweep, PG concurrent conflict 409 `decision_conflict`; expired approval returns 409 `approval_expired` but a blocked run is **not auto-cancelled** in the background | Recorded as limitation; blocked run can be cancelled by the operator via the existing cancel endpoint; docs corrected in design 004 §5.1/§10 | 006 |
| Per-run token/cost budgets pre-checked and post-accounted; pricing version; unknown flagged not zero | Matches: `BudgetService` pre-check/post-accounting, overrun increments, pricing version on every `model_calls` row, missing/partial usage => `tokens_unknown=true` + NULL cost + no budget delta; model budgets live in `ModelGateway`/`BudgetService` (not the tool gateway) | `reports/model_cost.md` measured deterministic fake (8 scenarios); OpenAI-compatible HTTP provider contract tested via MockTransport; **no paid real-provider call** was made (no key/budget) | 006 |
| Tool results are untrusted data: typed envelope, truncation, redaction, summary only | Matches: 256 KiB raw / 32 KiB model caps, `truncated=true`, recursive redaction, compact summary with no raw payload; real `search_policy` injected output proved policy/approvals/queue unchanged and no follow-on call | No change; recorded in `reports/policy_adversarial.md` (row 3) and `tests/adversarial/test_prompt_injection_workload.py` | 006 |
| Registry accepts stdio/streamable_http; real workload uses stdio `mcp-sql-agent` / RAG tools | Partial: `StdioMcpAdapter` is real and tested against an MCP SDK stdio fixture; **streamable HTTP adapter was not built**; workload uses in-process `RagToolAdapter` (deterministic lexical `search_policy` + SQLite read-only guard adapted from `mcp-sql-agent`, MIT) rather than spawning the prior repo; no subprocess startup benchmark | Recorded as documented M4 scope/limitation; registry still stores transport metadata for future HTTP adapter | 006 |
| Simple per-tool call count per run beyond budgets; cross-run limiter out of scope | Implemented per `(run_id, tool_name)` admitted-call count default 20 (`TOOL_MAX_CALLS_PER_RUN`), denied `rate_limited` before provider/approval with tool_call `budget_exceeded`, audit deny and no queue work; **best-effort per-process count**, not a distributed atomic quota | Cross-run/distributed quotas remain future work; limitation recorded in report/docs | 006 |
| Blocked run with expired approval is cancelled by policy | Approval becomes `expired` (lazy sweep/decide 409); the run remains `blocked` until an operator cancels it (no background auto-cancel) | Design wording corrected; recorded as limitation | 006 |
| Feature flag `TOOL_GATEWAY_ENABLED` default off for M1-M3, on for M4 | No `TOOL_GATEWAY_ENABLED` env flag was added; gateway route/runner is always wired and only invoked via gateway; rollback remains policy deny/route removal/schema downgrade | Recorded as implementation simplification; no silent direct-call fallback exists | 006 |
| Audit/history sanitised; console read-only later | `GET /runs/{id}/tool-calls` and `GET /audit?run_id=` implemented with read-time redaction; `/audit` unpaginated in M4; console is M5 | Documented limitation (scope by `run_id` for large audit exports); M5 console uses API only | 006 |
| Real paid model provider measured for `model_cost.md` (or deterministic fake plus cheapest model) | Deterministic fake measured; no paid API call due no key/budget | Accepted for M4 gate (local/mock allowed); optional budgeted spot check deferred | 006 |
