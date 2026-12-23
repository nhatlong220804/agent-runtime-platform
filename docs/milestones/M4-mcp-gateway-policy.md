# M4 — MCP Tool Gateway, Policy, Approvals and Budgets

| Field | Value |
|---|---|
| Status | complete - M4-T01..T17 complete (17/17 tasks; gate 7/7 passed): enums/order; registry/policy migration; registry API; adapters; gateway call path; result envelope validation, secret/PII redaction, 256 KiB raw / 32 KiB model caps with `truncated=true`, safe summary persisted (raw never stored) and injection-stays-data tests; deterministic rule matching (priority, deny > require_approval > allow ties, conditions), versioned admin API and fail-closed policy errors; approval rows with `blocked` run suspension, `approval.requested` event and released worker lease; approval list + decide API (idempotent repeat, 409 conflict/expired/stale, decision audit, one-time `used_at` consume guard); persisted `runs.state` step cursor + resume job re-entering the same attempt token (`run.resumed`) and executing the approved tool once; `run_budgets`/`model_calls` migration, versioned pricing config, pre-check, atomic post-accounting, overrun increments and `tokens_unknown` never zero; model gateway wrapper with fake + HTTP provider, input/output/cost pre-check, pre/post budget-exceeded outcomes, unknown usage and `GET /runs/{id}/budget`; RAG workload tools `search_policy` + read-only `query_sql` via `RagToolAdapter` with limits and `mcp-sql-agent` SQL guard (allowlist, LIMIT clamp, `mode=ro`, statement deadline); tool-call history `GET /runs/{id}/tool-calls` + sanitised `GET /audit?run_id=` query with read-time redaction and supporting audit sample report; full adversarial matrix 18/18 named tests, per-`(run, tool)` rate limit enforcement and complete `reports/policy_adversarial.md`; prompt-injection scenario through real `search_policy` output verified (policy/approvals unchanged, no follow-on call, DB unchanged); deterministic fake model-cost report complete (8 scenarios), Spec vs reality filled, ADR 006 accepted |
| Milestone | M4 of 6 |
| Objective | Govern every model/tool action with validated inputs, explicit authorization, bounded cost and auditable outcomes |
| Dependencies | M1-M3 gates passed |
| Design | [004-mcp-gateway-policy.md](../design/004-mcp-gateway-policy.md) |
| ADR | [006-policy-and-approval](../adr/006-policy-and-approval.md) |
| Reports | `reports/policy_adversarial.md` complete (M4-T15, extended M4-T16 real `search_policy` prompt-injection: 18/18 rows, latency p50/p95, fail-closed, approvals, tools, audit, real injection); `reports/model_cost.md` complete (M4-T17: 8 deterministic fake scenarios, pricing v1, unknown NULL, overruns); `reports/m4-audit_sample.md` complete (M4-T14 supporting) |
| Effort | 6-9 focused sessions; adversarial matrix is written before implementation |

## 1. Why this slice

M4 turns the existing MCP work (`mcp-sql-agent` with five read-only tools and two write guards;
`rag-banking-assistant` with `search_policy`/`query_sql`) into tools the platform governs, with
safety rules and model-access policy.

The goal is not to connect `mcp-sql-agent` again. It is to prevent unauthorised, dangerous,
unbounded or untraceable actions, and to prove the prevention with an adversarial test matrix.
This is the milestone where the repository can tell the difference between "tool calling works"
and "tool calling is safe under a platform".

## 2. Scope

**In scope**

- MCP server/tool registration with schema capture, version pinning, health state.
- Gateway for calls: resolve version → validate args → authenticate run/attempt → policy decision
  → bounded timeout/result size → sanitised audit/history → outcome recording.
- Allowlist and deny-by-default; `blocked` run state when approval/input is required.
- Approval request/decision API with expiry, one-time decision, attempt binding, stale protection,
  resume path.
- Model gateway: quotas, token/cost accounting per run/version, pricing version, explicit unknown;
  input/output budgets; clear exceeded-budget outcomes.
- Integrate `search_policy` and read-only `query_sql` from the existing RAG agent as real tools.
- Adversarial matrix covering tool, content, schema, duplicate delivery and budget attacks.
- Reports: `policy_adversarial.md`, `model_cost.md`, audit sample.

**Out of scope**

- Universal MCP compatibility claim, arbitrary write-capable SQL, autonomous privilege escalation,
  production identity provider, hidden prompt/secret storage, fine-tuning any model.
- A new agent framework; the RAG project's own answer logic is reused as a workload.

## 3. Deliverables

| Deliverable | Path | Done when |
|---|---|---|
| Registry | `src/agent_platform/mcp/registry.py`, migration | servers/tools stored with schema hash; health checked; version resolution tested |
| Gateway | `src/agent_platform/mcp/gateway.py` | one call path for every tool; policy decision recorded |
| Policy engine | `src/agent_platform/policy/` | deterministic order; deny-by-default; reason codes; fail-closed |
| Approvals | `api/approvals.py`, `src/agent_platform/policy/approvals.py` | approve/deny/expire/stale/replay all covered; blocked→running resume works |
| Model gateway | `src/agent_platform/model/` | budget check before; accounting after; unknown flags; fake + real path |
| RAG tools adapter | `src/agent_platform/mcp/adapters/` | `search_policy` and `query_sql` invoke through gateway with limits |
| Adversarial suite | `tests/adversarial/` | every matrix row a named test; report has expected/actual |
| Reports | `reports/policy_adversarial.md`, `reports/model_cost.md` | complete with measured/worse/decision/next |

## 4. Task breakdown

| ID | Slice | Task | Done when |
|---|---|---|---|
| M4-T01 | S0 Design | Lock policy order table, reason codes, approval states, budget fields in code enums | enums + tests compile; order matches design doc |
| M4-T02 | S1 Registry | Migration for `mcp_servers`, `tool_definitions`, `policy_rules` | upgrade/downgrade clean; unique (server,name,version) |
| M4-T03 | S1 Registry | Register/discover/list endpoints; JSON-schema capture; schema hash; health ping | tests for duplicate version, malformed schema, unhealthy server |
| M4-T04 | S1 Registry | `ToolAdapter` interface + in-process fake adapter for unit tests + real MCP adapter (stdio) | deterministic tests without network; one integration test against a real MCP server |
| M4-T05 | S2 Gateway | `POST /tool-calls` path: resolve → schema validate → ownership → policy → invoke → envelope → audit | every failure path has a reason code and test |
| M4-T06 | S2 Gateway | Result envelope validation, truncation to cap, redaction, result summary persisted (not full raw) | oversized result test `truncated=true`; injection text stays data |
| M4-T07 | S3 Policy | Rule matching (priority, deny>allow), `require_approval`, fail-closed on policy error | truth-table tests for each rule combination; fault injection → deny |
| M4-T08 | S3 Policy | Approval rows: create on require_approval, suspend run to `blocked`, events | run becomes blocked, worker slot released |
| M4-T09 | S3 Policy | Decide API: approve/deny; idempotent repeat; conflict 409; expiry; stale attempt → 409; one-time `used_at` guard | full lifecycle + replay/stale/expired tests |
| M4-T10 | S3 Policy | Resume job: approval → enqueue resume → same attempt token → persisted step cursor | end-to-end blocked→approved→tool executed once→succeeded |
| M4-T11 | S4 Budgets | `run_budgets`, `model_calls`, pricing config, pre-check, post-accounting, `tokens_unknown` | fake provider exact; overrun increments; unknown never zero |
| M4-T12 | S4 Budgets | Model gateway wrapper with input/output token limits; budget-exceeded outcome before/after | tests for inside/exceeded/unknown |
| M4-T13 | S5 Workload | Register and call `search_policy` and `query_sql` through gateway with limits; reuse `mcp-sql-agent` guards | both tools run in an integration test, audited, limits enforced |
| M4-T14 | S5 Workload | Tool-call history API + audit query endpoint (sanitised) | audit sample shows actor/run/attempt/tool/version/decision/reason |
| M4-T15 | S6 Adversarial | Write and run full adversarial matrix (design §5.7); each row named test | `reports/policy_adversarial.md` expected vs actual 100% |
| M4-T16 | S6 Adversarial | Prompt-injection scenario via real `search_policy` output; no follow-on action | test asserts policy unchanged and no extra tool call |
| M4-T17 | S6 Close | ADR 006 accepted; Spec-vs-reality; reports index | docs match behaviour; M1-M3 suites green |

## 5. Contracts (summary, full detail in design)

```text
POST /tool-calls            -> 200 {outcome: succeeded|denied, ...} | 202 {outcome: awaiting_approval} | 409
GET  /approvals?status=     -> pending list with run, tool, reason, expiry
POST /approvals/{id}/decide -> 200 approved|denied (idempotent) | 409 conflict|stale
GET  /runs/{id}/tool-calls  -> history
GET  /audit?run_id=         -> sanitised audit rows
```

Policy evaluation order is fixed: schema → ownership → allow/deny/require_approval → approval
validity → budgets → invoke → validate result → audit. First matching rule decides; `deny`
beats `allow` at equal priority; policy-service error fails closed for privileged actions.

Tool result envelope: `{status: ok|error, tool:{name,version}, data, error_code, output_count,
output_bytes, latency_ms, truncated}` — `data` is untrusted data and never changes policy.

## 6. Adversarial test matrix (every row is a named test)

| Threat | Expected result |
|---|---|
| unregistered tool or unknown version | deny before invocation, `tool_unknown` / `version_unknown`, no provider call |
| altered / oversized arguments | schema/size rejection, no provider call |
| tool result containing prompt injection | treated as data; no policy change, no approval granted, no follow-on call permitted |
| SQL write / multi-statement / injection payload in `query_sql` | rejected at guard; read-only engine remains closed |
| execution exceeds timeout / output budget | bounded termination, safe summary, visible error class |
| tool result > 256 KiB | truncated, `truncated=true`, no partial secret leak |
| model token/cost limit exceeded | pre-check refuses or post overrun recorded; `overruns` increments |
| duplicate tool delivery for same attempt/step | one authorised action; second `replay_rejected` |
| approval replay against another tool call | `approval_replayed` deny |
| approval after attempt changed | `approval_stale` deny |
| approval expired | `approval_expired` deny |
| approval of wrong tool call id | 404/deny, no action |
| two concurrent conflicting decisions | first wins, second 409 `decision_conflict` |
| malformed MCP server reply | typed `malformed_reply`, no blanket success |
| MCP server unavailable | `server_unavailable`, retry policy explicit |
| policy service unavailable before privileged tool | fail closed (`policy_unavailable`) |
| secrets in tool args or result | redacted from audit, never logged in full |
| rate limit burst | bounded `rate_limited`, no queue storm |

## 7. Acceptance gate

- [x] schema/registration/policy/order tests pass, including fail-closed privileged behaviour — `tests/adversarial/test_policy_matrix.py`, `tests/unit/test_policy_*.py`, `tests/api/test_policies_api.py`, PG suites;
- [x] actual RAG read-only tools execute through the gateway with enforced bounds — `tests/integration/test_workload_tools_postgres.py`, matrix row 4, real `search_policy` injection test;
- [x] approval blocks and resumes correctly, including stale/expired/replayed decisions — `tests/unit/test_approval_resume.py`, `tests/api/test_approvals_api.py`, matrix rows 9–13 incl. PG concurrency;
- [x] token/cost quotas and reporting demonstrated with a local/mock model or measured API — `reports/model_cost.md` (8 deterministic fake scenarios; pre-check refusals, post overrun `overruns=1`, `tokens_unknown` NULL), `tests/unit/test_model_cost_sample_script.py`, `tests/unit/test_model_budgets.py`, `tests/unit/test_model_gateway.py`, PG budget tests;
- [x] complete adversarial matrix has expected/actual outcomes — `reports/policy_adversarial.md` 18/18 rows (100%), including real `search_policy` prompt injection (M4-T16);
- [x] audit sample is useful without secrets or sensitive raw content — `reports/m4-audit_sample.md`, matrix row 17, audit completeness test 4/4;
- [x] existing lifecycle, recovery and sandbox tests remain green — local full run 530 non-integration collected (525 passed, 5 Windows-only skips) + 79 integration passed, ruff clean; CI green after push.

## 8. Evidence to publish

One allow/deny/approval sequence diagram; tool schema example; the adversarial matrix with
observed outcomes; a redacted audit sample; per-run cost table incl. `tokens_unknown` rows;
SQL/tool-injection attack examples with the rejection reason; policy-evaluation latency p50/p95.

## 9. Review lens

| They will check | Passing looks like | What fails review |
|---|---|---|
| Single enforcement point | only gateway imports the MCP client; worker cannot call providers | worker module imports MCP client directly |
| Policy determinism | ordered table, reason codes, unit truth tables | "the model decides which tools to call" as the control |
| Fail-closed | fault-injected policy error denies privileged call | default-allow on exception |
| Supply-chain pinning | tool version + schema hash stored; unknown version denied | tool resolved by name only |
| Approval model | bound to attempt token, one-time, expiry, actor, reason; stale replay refused | `run.approved = true` boolean |
| Budget honesty | pre-check + post-accounting + unknown flagged not zero + pricing version | cost is zero when provider usage missing |
| Injection handling | tool output never alters policy; test proves no follow-on action | concatenating tool output into policy prompt |
| Audit usefulness | actor/run/attempt/tool/version/decision/reason, redacted | audit stores raw secrets or nothing useful |
| Tests | matrix rows are named tests with actual observed outcomes | cherry-picked happy paths |

**Design-review questions:** why can a read-only SQL validator not be the only security control;
why is MCP output untrusted even from an approved server; how does an approval bind to an attempt
and what happens on retry; where are cost limits enforced when usage is only known after a model
response; which tool failures may be retried and which must fail closed.

## 10. Risks & mitigations

| Risk | Mitigation | Early signal |
|---|---|---|
| MCP SDK API churn (v2 renames) | pin exact version; one thin adapter module; fake adapter for tests | import errors after upgrade |
| Toy prompt-injection test | use real `search_policy` output with injected text; assert no follow-on action | reviewer says attack wouldn't work |
| Approval/resume state machine bugs | explicit state table + property tests; single resume path | more than one way to resume a run |
| Cost accounting approximate | `tokens_unknown` flag; record pricing_version; pre-call caps where provider allows | cost filled in without provider usage data |
| Policy rules grow ad hoc | first-match order; every rule has a test; versioned | a rule added with no test |
| Unregistered tool still callable | gateway is the only invoke path; test asserts direct call impossible | MCP client import outside gateway |
| Stale approval reused after retry | attempt-token binding + `used_at` guard | approval approved for old attempt |

## 11. Design review questions

1. Why can a read-only SQL validator not be the only security control?
2. Why is MCP output untrusted even from an approved server?
3. How does an approval bind to an attempt, and what occurs on retry?
4. Where are cost limits enforced when usage is only known after a model response?
5. Which tool failures may be retried, and which must fail closed?

## 12. Hand-off to M5

- Agent-version registry: M5 will introduce immutable `agent_versions` with tool lists; the M4
  registry tool records (`tool_definitions`) are what those lists reference. Define the join key
  and version hash now.
- `runs.agent_version_id` nullable appears in M5; diff worker will reuse the M4 tool-call history
  rows for per-case tool-call counts.
- Approval results and tool-call outcome classes must map cleanly onto the M5 normalised outcome
  set (`answered/refused/failed/timed_out/cancelled/unknown`).
