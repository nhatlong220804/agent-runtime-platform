# ADR 006 — Deterministic Tool Policy, Attempt-Bound Approvals and Budgets

| Field | Value |
|---|---|
| Status | proposed (accepted at M4 start; not implemented) |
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

Not implemented yet. Fill after M4.
