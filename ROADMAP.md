# Roadmap

The platform is built in vertical, measurable slices. Each milestone has a design doc, an
acceptance gate, a test matrix and a report; a milestone is complete only when the gate passes
with evidence. The live board is [`docs/STATUS.md`](docs/STATUS.md) and the task list is
[`docs/TASK_BOARD.md`](docs/TASK_BOARD.md).

## Principles

1. **State is durable and explicit.** PostgreSQL is the source of truth for runs and events;
   queues transport identifiers, not facts.
2. **One writer per transition.** Every state change is a guarded update on status and version;
   a stale writer affects zero rows and emits no conflicting event.
3. **Isolation before capability.** Untrusted workloads run in bounded containers before
   triggers, tools or consoles are added.
4. **Correctness before speed.** Benchmarks run only after a restore is byte-equivalent and path
   safe; performance claims name the baseline, dataset, cache state and hardware.
5. **Numbers need artifacts.** A number enters the README only after a committed report contains
   it and a command reproduces it (`docs/CLAIMS_REGISTER.md`).
6. **No silent drift.** Designs and ADRs carry a `Spec vs reality` record; limitations are
   stated where readers will see them.

## Milestones

| Milestone | Objective | Main evidence | Status |
|---|---|---|---|
| [M1 — Durable run foundation](docs/milestones/M1-foundation.md) | Idempotent run API → PostgreSQL → Redis/RQ → worker lifecycle | 80 unit/API + 12 integration tests, compose smoke, [`m1-verification.md`](reports/m1-verification.md) | **complete** |
| [M2 - Sandbox + workspace](docs/milestones/M2-sandbox-workspace.md) | Isolated per-run execution and a fast, correct content-addressed workspace store | 21 Docker integration tests (isolation, mapping, output, signals, workspace restore/snapshot), manifest/blob store/restore/fixtures, profile-driven path fix, full 20k–50k matrix + complete [`snapshot_benchmark.md`](reports/snapshot_benchmark.md) (tar fastest; incremental warm snapshot 31–35% faster than copy but slower than tar; target not met, no speedup claim), M1 integration under `RUNNER=sandbox` in CI | **complete — gate passed** (14/14 tasks, 9/9 gates, 2026-12-20) |
| [M3 — Triggers, observability, recovery](docs/milestones/M3-scheduler-observability-recovery.md) | Cron/webhook/chat triggers, event stream, traces/metrics/logs, attempt-token fencing and crash recovery | M3-T01 trigger identity migration + schedules table verified on PG 16; M3-T02 advisory-lock scheduler loop (two instances → one run per slot, deterministic trigger key, overdue no burst); M3-T03 DST-aware cron slots + skipped/missed-slot warnings; M3-T04 signed HMAC webhook trigger (±300 s skew, constant-time compare, delivery-id dedupe); M3-T05 `/schedules` CRUD + chat trigger variant; M3-T06 cursor event history + SSE replay/poll/heartbeat/close; M3-T07 lease columns + token-minting claim + token-guarded heartbeat/terminal writes (5 s/30 s TTL, stale attempts 0 rows); M3-T08 lease-expiry reaper (backoff/fail/cancel branches, grace boundary, guarded no double recovery); M3-T09 zombie-worker rejection log + two-worker PG test (no terminal event from stale attempt); M3-T10 OTel span tree + traceparent via RQ job meta + `runs.trace_id`; M3-T11 low-cardinality Prometheus metrics + `/metrics` + request-latency middleware (forbidden labels, 350-line bound); M3-T12 JSON logs with redaction + event taxonomy scripted test + complete `reports/m3-observability.md`; M3-T13 load harness + complete `reports/load_test.md` (30/50 concurrent, 0 errors; GET p95 met; POST p95 missed target); SSE terminal-drain fix BUG-017; M3-T14 100k-event query bench + EXPLAIN plans + complete `reports/event_query.md` (all p95 6.9–11.6 ms < 200 ms, indexes confirmed); M3-T15 chaos worker-kill + zombie harness, RetryScheduler short-TTL lock failover and delayed-retry ceiling fixes (BUG-018/019), worker-kill recovery 40.565 s and zombie immunity 40.350 s (<60 s target met); M3-T16 reconciler (Redis restart, 5 s tick / 30 s age) + resilience chaos harness: Redis crash restart all 4 lost jobs re-enqueued once/attempt 1 (26.451 s), duplicate scheduler 2 workers → 1 cron run (+200.7 ms), DB outage readiness 503/200 (recovery 0.444 s) + new run ok, poison failed lease_expired attempt 2 no attempt 3; complete `reports/chaos.md` (8/15 reports); M3-T17 accepted ADR 004/005/007 with Spec vs reality + recorded limitations, reports index 8/15, gate 8/8 passed | **complete — gate passed 8/8** (17/17 tasks) |
| [M4 - MCP gateway, policy, budgets](docs/milestones/M4-mcp-gateway-policy.md) | Governed tool calls with deny-by-default policy, one-time approvals and token/cost budgets | M4-T01 policy enums/order; M4-T02 migration `0005_m4_registry`; M4-T03 registry API/schema hash/health; M4-T04 adapters (`mcp==2.4.0`); M4-T05 `POST /tool-calls` gateway + `0006_m4_tool_calls`; M4-T06 result envelope validation/redaction/caps (256 KiB raw / 32 KiB model, `truncated=true`) + compact summary no raw, injection-stays-data tests; M4-T07 deterministic rule matching (priority, deny > require_approval > allow ties, conditions), versioned `POST/PATCH /policies`, fail-closed `policy_unavailable`; M4-T08 migration `0007_m4_approvals`, pending approval row + `awaiting_approval` tool call, run `blocked` with lease released and `approval.requested` event (202, no provider call; suspend race fails closed stale); M4-T09 `GET /approvals` + `POST /approvals/{id}/decide`, idempotent repeat, 409 conflict/expired/stale, decision audit, atomic one-time `used_at` consume guard; M4-T10 migration `0008_m4_resume` (`runs.state` step cursor), approve-enqueued resume job same attempt token `blocked -> running` (`run.resumed`), `ToolCallingRunner` re-entry at saved step, gateway once-only approved execution, changed args replay_rejected, expired/stale/replayed fail closed, duplicate resume skipped; M4-T11 migration `0009_m4_budgets` (`run_budgets`/`model_calls`), versioned pricing config, pre-check tokens/cost, exact atomic post-accounting, overrun increments, `tokens_unknown` never zero; M4-T12 model gateway wrapper fake/HTTP provider, input/output/cost pre-check, pre/post budget-exceeded outcomes, unknown usage, safe provider errors, `GET /runs/{id}/budget`; M4-T13 `sql_guard.py` read-only SQL guard reused from `mcp-sql-agent` (single SELECT/WITH, allowlist, LIMIT clamp, `mode=ro` + authorizer) + `RagToolAdapter` `search_policy`/`query_sql` schema limits and statement/search deadlines + gateway per-tool timeout enforcement (10 s default, 5 s/3 s); M4-T14 tool-call history `GET /runs/{id}/tool-calls` (status, policy rule/version/effect, latency, compact summary, no raw output) + sanitised `GET /audit?run_id=` (read-time redaction, approval audit, 404 filtering) + `scripts/audit_sample.py` + complete supporting `reports/m4-audit_sample.md`; M4-T15 full 18/18 adversarial matrix as named tests (`tests/adversarial/`), policy latency p50 0.0162/p95 0.0200 ms (<10 ms), per-`(run, tool)` rate limit default 20 (`TOOL_MAX_CALLS_PER_RUN`) denying `rate_limited` before invoke with no queue storm, complete `reports/policy_adversarial.md` (fail-closed, approvals, real tools, audit completeness); M4-T16 real `search_policy` prompt-injection scenario (injected output stays data, policy/approvals/events/queue unchanged, follow-on `query_sql` denied before adapter, SQLite DB unchanged); M4-T17 model cost report complete (8 deterministic fake scenarios, pricing v1, pre-check refusals, post overruns `overruns=1`, `tokens_unknown` cost NULL, no paid API call) + ADR 006 accepted + Spec vs reality filled + M4 gate 7/7 passed | **complete - gate passed 7/7** (17/17 tasks) |
| [M5 — Version diff + console](docs/milestones/M5-version-diff-console.md) | Paired comparison of two agent versions and a read-only React/TypeScript console | M5-T01 migration `0010_m5_registry` (agents, immutable agent_versions via PG trigger, fixture_sets, fixtures, diff_jobs, diff_items, nullable runs.agent_version_id FK; 2 PG migration tests); M5-T02 version API (`POST/GET /agents/{name}/versions`, `GET /agent-versions/{id}`, canonical `config_hash`, content-addressed `prompt_ref`, M4 tool-definition refs, 409 duplicate, 404 unknown; 5 unit + 4 API + 1 PG tests); M5-T03 fixture sets (`fixtures/` + `api/fixtures.py`, vendored RAG golden v2 150-question snapshot SHA-256 `e434d01c...`, canonical hash over sorted `{name,payload}` items, deterministic subsets including `smoke`, paginated items, `scripts/seed_fixtures.py` idempotent; 10 unit + 3 API + 1 PG tests); M5-T04 async diff job API + dedicated `diffs` worker (`POST /diffs` 202, `GET /diffs`, `GET /diffs/{id}`, guarded queued->running->succeeded/failed, controlled base/candidate runs per fixture linked to `runs.agent_version_id` with `trigger_type=diff`, bounded concurrency/wait, timeout exclusions, partial/wholesale failure rules, `diff_items` run links + summary/provenance; compose `diff-worker`; 8 unit + 2 API + 2 PG + config tests); M5-T05..T11 paired comparison rules, diff detail/items API, console scaffold, runs list, run detail, diff views and accessibility pass (WCAG A/AA axe 0 violations, 22 Playwright, 45 Vitest); M5-T12 real two-version RAG diff (150 compared, 44 outcome regressions, cost/token unknown); M5-T13 static console service in compose smoke + reports `version_diff.md`/`console_e2e.md` + ADR 008/009 accepted + Spec vs reality (619 non-integration / 86 integration; bundle scan clean) | **complete - gate passed 8/8** (13/13 tasks) |
| [M6 - Delivery and operations](docs/milestones/M6-production-delivery.md) | Reproducible deployment, SLO, runbook, rollback drill and release evidence | M6-T01 final compose + clean start 45.3 s no-cache (base images warm; `reports/clean_start.md`); M6-T02 multi-stage non-root digest-pinned images, 0 secret history hits (`reports/image_audit.md`) | complete - gate passed 10/10 (13/13 tasks; tag `v0.1.0`) |

## Milestone delivery log (M1-M6 complete; `v0.1.0` released 2026-12-24)

M2 is complete: sandbox runner + isolation, bounded output/signals, workspace manifest v1,
content-addressed blob store + fail-closed restore, fixtures, profiling + full 20k–50k benchmark,
and `RUNNER=sandbox` worker/API wiring with workspace restore/snapshot (manifest ref in run
output). ADR 002/003 accepted; M2 gate passed 14/14 tasks, 9/9 checks.

M3-T01..T06 are done: trigger identity columns (`trigger_key` partial unique index, `schedule_id`
FK) + `schedules` table, the advisory-lock scheduler loop (cron slot math, deterministic trigger
key, one run per due slot, overdue no burst), DST-aware slots with skipped/missed-slot warnings,
the signed HMAC webhook trigger (`POST /webhooks/{source}`, ±300 s skew, constant-time compare,
delivery-id/body-hash dedupe), `/schedules` CRUD with validation/recompute, the
`POST /runs?trigger_type=chat` variant, cursor event history + SSE replay/poll/heartbeat/close, and
lease/token fencing (claim token, token-guarded heartbeat and terminal/retry/cancel writes, 5 s
heartbeat / 30 s TTL), and the lease-expiry reaper (backoff/fail/cancel branches, guarded
no-double-recovery), and zombie-worker rejection logging with a two-worker PG integration test.
M3-T10..T13 are done: OTel traces, low-cardinality Prometheus metrics + `/metrics`, JSON logs
with redaction + event taxonomy (`reports/m3-observability.md` complete), and the 30/50 concurrent
load harness/report (`reports/load_test.md` complete; GET p95 met, POST p95 missed; SSE
drain race fixed), and the 100k-event query benchmark/EXPLAIN (`reports/event_query.md`
complete; all p95 < 200 ms, index scans confirmed). M3-T15/T16 are done: complete chaos suite
measured (worker kill 40.565 s, zombie 40.350 s, Redis crash restart reconciled all 4 lost jobs
once in 26.451 s, duplicate scheduler one cron run +200.7 ms, DB outage readiness 503/200
recovery 0.444 s, poison failed at attempt 2; RetryScheduler failover BUG-018 + retry ceiling
BUG-019 fixed), `reports/chaos.md` complete (8/15 reports), and M3-T17 closes the milestone
(ADR 004/005/007 accepted, Spec vs reality + limitations recorded, M3 gate 8/8 passed).

M4-T01 is done: `src/agent_platform/policy/enums.py` + `policy/__init__.py` lock the deterministic
10-stage policy evaluation order table, 21 reason codes, approval states/decisions/transitions,
9 tool-call statuses and 7 run-budget fields (with limit/usage/counter sets) in code, backed by
6 unit tests. M4-T02 adds migration `0005_m4_registry` + ORM rows (`McpServerRow`, `ToolDefinitionRow`,
`PolicyRuleRow`) for `mcp_servers`, `tool_definitions` (unique `(server_id, name, version)`) and
`policy_rules` (effect check), verified with 2 PostgreSQL migration tests. M4-T03 adds the registry
API (`POST/GET /mcp/servers`, discover, health ping, `GET /tools`) with schema capture/hash,
idempotent discovery, conflict/malformed/unhealthy handling and SQL/in-memory repo support
5 unit + 4 API + 1 PG tests). M4-T04 adds `mcp/adapters/` (`ToolAdapter` protocol, deterministic
`FakeToolAdapter`, real `StdioMcpAdapter` on pinned `mcp==2.4.0`, default app wiring) with 4 unit +
1 API + 1 real MCP SDK stdio fixture integration test. M4-T05 adds `POST /tool-calls` gateway
path + migration `0006_m4_tool_calls` (`tool_calls`/`audit_events`), argument validation/16 KiB
cap, ownership/replay fencing, allow/default-deny policy foundation, basic envelope and audit
persistence, with every failure path reason-coded and tested (3 arg + 3 policy + 8 API + 2 PG
tests). M4-T06 hardens result envelopes: recursive secret/PII redaction, 256 KiB raw / 32 KiB
model caps with `truncated=true` preview, compact summary/audit persistence with no raw payload,
invalid result -> `result_invalid`, injection text stays data (4 unit + 3 API + PG assertions;
BUG-020 redaction guard). M4-T07 adds deterministic policy rules and admin management:
conditions subset (`risk_class`, `arg_keys`, `arg_equals`, `arg_max_length`, all ANDed, literal
JSON), priority ordering with deny > require_approval > allow at equal priority then higher
`rule_version`/id, 15-row combination truth table (28 policy engine tests), `PolicyService`
fail-closed on lookup/evaluation errors, `POST/PATCH /policies` versioned supersede edits with
idempotent no-op and 404/422 handling (12 API tests), gateway `policy_unavailable` deny with
`policy_rule_id`/`rule_version` audited and `require_approval` still fail-closed denied until
T08 (7 API tests + PG supersede/deny/malformed-condition test; 68 integration tests local).
M4-T08 adds approval rows and `blocked` suspension: migration `0007_m4_approvals`
(`approvals` with unique `tool_call_id`, run/attempt binding, expiry, one-time
`used_at`/`used_by_tool_call_id`, status/decision checks, and `tool_calls.approval_id`), repo
SQL/memory approval methods, `RunService.suspend_for_approval` (guarded running -> blocked,
lease cleared, `attempt_token` kept, `approval.requested` taxonomy event), gateway 202
`awaiting_approval` response with pending approval and no provider call, stale fail-closed on
a lost suspension guard race, blocked runs rejecting duplicate/new calls 409, and worker slot
release proven by heartbeat/completion/claim failures, reaper exclusion and stale in-flight
worker completion (unit 3 approvals + 1 worker + API 3 + PG approvals test; total local 463
non-integration / 69 integration). M4-T09 adds the approval decide API and one-time guard:
`ApprovalService` list/decide/consume (`GET /approvals?status=`, `POST /approvals/{id}/decide`),
lazy pending expiry/stale sweep, guarded pending -> approved|denied transition with idempotent
identical repeats and 409 `decision_conflict`/`approval_expired`/`approval_stale`, decision
audit `approval.decide`, and atomic `used_at` consume guard (`approval_replayed`); repo
`transition_approval`/`mark_approval_used`, domain errors and 4 unit + 5 API tests plus PG
lifecycle/concurrency test (total local 472 non-integration / 70 integration). M4-T10 adds the
resume path: migration `0008_m4_resume` (`runs.state`), approve-enqueued resume job, guarded
`blocked -> running` with the same attempt token (`run.resumed`), `ToolCallingRunner` re-entry
at the persisted step cursor, gateway once-only approved execution (changed args replay_rejected;
expired/stale/replayed fail closed) and duplicate resume skip (4 unit + API + PG migration/end-to-
end + Redis enqueue tests; total local 477 non-integration / 73 integration). M4-T11 adds run
budgets and model-call accounting: migration `0009_m4_budgets`, versioned pricing config
(`MODEL_PRICING_JSON`, `local-free-v1`), pre-check tokens/cost, atomic exact post-accounting,
overrun increments and `tokens_unknown` cost NULL/no budget delta (5 unit + config + 2 PG tests;
total local 483 non-integration / 75 integration). M4-T12 adds the model gateway wrapper (fake
+ OpenAI-compatible HTTP provider, pre/post `budget_exceeded` outcomes, unknown usage, safe
provider errors) and `GET /runs/{id}/budget` (8 unit + API + PG tests; total local 492
non-integration / 76 integration). M4-T13 adds the RAG workload tools: `RagToolAdapter`
(`search_policy` deterministic citations, query/k/filter limits, 5 s deadline; `query_sql`
read-only guard adapted from `mcp-sql-agent`, allowlisted tables, 200-row LIMIT clamp,
`mode=ro` + authorizer, 3 s statement deadline) and gateway per-tool timeouts (10 s default,
5 s/3 s; timeout -> failed/timeout audited), with 6 unit + gateway timeout + 3 API + 1 PG tests
(total local 502 non-integration / 77 integration). M4-T14 adds read-only tool-call history
(`GET /runs/{id}/tool-calls`, policy rule id/version/effect, latency, compact summary, no raw
output/arguments) and the sanitised audit query (`GET /audit?run_id=`, read-time redaction via
`redact_text`/`sanitize_fields`, optional run filter, 404 on unknown/malformed runs) plus
`scripts/audit_sample.py` and supporting `reports/m4-audit_sample.md` (3 API + 1 script unit +
1 PG tests; total local 506 non-integration / 78 integration). M4-T15 adds the full
adversarial matrix (17 non-integration named row tests + PG concurrent-decision test + 2
supporting report tests + 2 rate-limit unit tests), per-`(run, tool)` rate limiting
(`TOOL_MAX_CALLS_PER_RUN=20`, default 20, denied before invoke) and complete
`reports/policy_adversarial.md` (18/18 expected vs actual; policy latency p50 0.0162 ms /
p95 0.0200 ms; fail-closed 1/1; audit completeness 4/4; total local 527 non-integration /
79 integration). M4-T16 adds the real `search_policy` prompt-injection scenario (`tests/adversarial/
test_prompt_injection_workload.py`; 1 test), extending `reports/policy_adversarial.md` row 3
with injected-output-as-data, policy/approval unchanged, no follow-on provider call and DB
unchanged (total local 528 non-integration / 79 integration). M4-T17 completes
`reports/model_cost.md` (8 deterministic fake scenarios; pricing v1; pre-check refusals;
post overrun `overruns=1`; `tokens_unknown` cost NULL; no paid API call) with 2 script tests,
accepts ADR 006, fills design 004 Spec vs reality/open questions and closes M4 gate 7/7
(total local 530 non-integration / 79 integration; reports 10/15). Next: M5 planning.
M5-T01 adds migration `0010_m5_registry` (`agents`, `agent_versions` immutable via PG
trigger, `fixture_sets`, `fixtures`, `diff_jobs`, `diff_items`, nullable
`runs.agent_version_id` FK) with 2 PG migration/immutability tests (total local 530
non-integration / 81 integration; M5 1/13 tasks). M5-T02 adds `versions/` (contracts, errors,
service) + `api/versions.py`: `POST /agents/{name}/versions` (201; duplicate 409
`version_exists`), `GET /agents/{name}/versions` (ordered by `created_at`, `version`, `id`; 404
`agent_not_found`), `GET /agent-versions/{id}` (404 `agent_version_not_found`), canonical
`config_hash = sha256(canonical {version, model, prompt_ref, tools, settings})`, prompt ref
`sha256:<64 lowercase hex>` over UTF-8 prompt text (not stored), tool refs `{name, version}`
validated against M4 `tool_definitions` (unknown 422 `tool_reference_unknown`), settings
canonical JSON <=16 KiB, max 64 tools, no mutation routes; SQL+memory repo methods and 5 unit
+ 4 API + 1 PG tests (total local 539 non-integration / 82 integration; M5 2/13 tasks). Next:
M5-T03 adds `fixtures/` (`contracts`, `errors`, `loader`, `service`) + `api/fixtures.py` and a
vendored snapshot of `projects/02-rag-agent/eval/golden.jsonl` (golden v2, 150 questions,
`src/agent_platform/fixtures/data/rag_banking_golden_v2.jsonl`, SHA-256 `e434d01c...`):
`POST /fixture-sets` from explicit `{name, source?, items: [{name, payload}]}` or
`generator=rag_golden_set` with subsets `all|smoke|dev|held-out|answerable|unanswerable`
(`smoke` = q-001, q-003, q-006, q-013, q-016); `fixture_set_hash =
sha256(canonical_json(sorted [{name, payload}] by name))` changes iff items change; `GET
/fixture-sets` metadata list; `GET /fixture-sets/{id}?limit=&offset=` returns paginated items
(`items, limit, offset, count`, default 20 max 100, unknown 404 `fixture_set_not_found`);
`scripts/seed_fixtures.py` seeds the golden set idempotently by content hash (`--dry-run`,
`--subset`, `--path`, `--name`); 10 unit + 3 API + 1 PG tests (total local 552 non-integration
/ 83 integration; M5 3/13 tasks). M5-T04 adds `diff/` (`contracts`, `errors`, `service`, `worker`) +
`api/diffs.py` + compose `diff-worker` on dedicated RQ queue `diffs`: `POST /diffs` 202
`{diff_id, status:queued}`, `GET /diffs?status=`, `GET /diffs/{id}` (404 `diff_not_found`);
worker claims queued->running atomically, creates base+candidate runs per fixture with
`trigger_type=diff`, `runs.agent_version_id`, deterministic idempotency keys and common
timeout/max_attempts, dispatches within bounded concurrency alternating base/candidate
order, waits until terminal or bound, cancels stragglers with `base_timeout`/
`candidate_timeout` exclusions, persists `diff_items` run links + summary/provenance,
fails `base_run_failures`/`candidate_run_failures`/missing reference/`queue_unavailable`,
keeps partial failures for T05/T06 and skips duplicate delivery; `RunOut` exposes
`agent_version_id`; 8 unit + 2 API + 2 PG tests (total local 563 non-integration / 85
integration; M5 4/13 tasks). M5-T05 adds `diff/compare.py` paired comparison wired into
`DiffWorker`: six outcome classes (`unknown` -> explicit `invalid_outcome` exclusion),
latency from run start/finish, cost/tokens from `model_calls` with unknown staying null
(never zero; affected summary sums null), flags `outcome_changed`/`new_failure`/
`fixed_failure`/`latency_regression`/`cost_delta` plus explanation codes, inclusive latency
threshold max(50 ms, 20% of base) on completed pairs, uncontrolled concurrency suppression,
summary design keys (`compared`/`excluded`/`cost_delta_sum`/`tokens_in_sum`/`tokens_out_sum`/
`unknown_cost_n`/answered counts) and provenance concurrency sides/uncontrolled/threshold;
10 compare unit + 5 worker tests + enriched PG item assertions (total local 578
non-integration / 85 integration; M5 5/13 tasks). M5-T06 exposes persisted diff evidence:
`GET /diffs/{id}` + list rows return `exclusions`/`regressions`/separate `fixed_failures`
(empty lists for pending/failed jobs without items); `GET /diffs/{id}/items?limit=&offset=&flag=`
paginates ordered rows (default 20, max 100, known flags validated 422, filtered count);
`GET /diffs/{id}/items/{fixture}` accepts fixture id/name (404 `diff_item_not_found`);
per-item cost 6dp string or null, nullable metrics/tokens, outcome flags/codes/exclusions;
3 API contract tests (pending/completed/failed/excluded) + 1 PG exclusions persistence test
(total local 581 non-integration / 86 integration; M5 6/13 tasks). M5-T07 adds `console/`
scaffold (Vite 7 + React 19 + TypeScript 5.9, ESLint 9, Vitest 5): runtime
`/config.js` `window.__CONSOLE_CONFIG__` API base/token parser with config-error screen and
no baked token; typed `ApiClient`/`ApiError` covering runs/events/tool-calls/versions/
fixtures/diffs/items/createDiff; layout shell routes `/runs`, `/runs/:runId`, `/diffs`,
`/diffs/:diffId` + `/` -> `/runs` + not-found, accessible skip/nav/main/footer, light/dark
CSS; 9 console tests, eslint/typecheck/build green (JS 270.37 kB / 85.59 kB gzip); CI
`lint-test` runs console npm ci/lint/typecheck/test/build. M5-T08 adds the `/runs` list
view: `GET /runs` validated `trigger_type` filter (SQL/memory/service/API; unknown 422);
URL-synced status/agent/trigger/offset filters sent with limit 20 + offset; labelled form
with Apply (offset reset) and Reset; Previous/Next pagination with `Showing X–Y of Z runs`
and `Page N of M`; text+glyph+tone `StatusBadge` for seven statuses; distinct
loading/empty/error states with API code/message + Retry; stale rows never shown as current
(previous request aborted); hostile names rendered as text; story-like fixtures in
`src/fixtures/runs.ts`; 16 new Vitest tests (25 total), ESLint/typecheck/build green
(JS 277.59 kB / 87.93 kB gzip); Playwright 1.66 e2e list (5 tests) against deterministic
`console/e2e/server.mjs` mock API/static harness; CI installs Chromium and runs `npm run
e2e`; Python 616 non-integration (611 passed, 5 skipped local) / 86 integration. M5-T09
adds `/runs/:runId` detail: summary + failure class/trace/UTC timestamps; full event history
via `after_seq` cursor loop, deduped and sorted strictly by `seq`; compact tool-call table
(step/tool/status/policy/latency/output bytes/error) with raw `result_summary`/
`args_summary`/run `output` never rendered; independent loading/empty/error+Retry sections
so partial failure keeps summary + tool calls; `Back to runs` and keyboard operable;
`lib/events.ts` + `lib/errors.ts`; 8 new Vitest tests (33 total), 4 new Playwright
run-detail tests (9 total; shuffled-timeline order, partial retry, unknown run, keyboard
Tab/Enter); build JS 285.45 kB / 89.30 kB gzip. M5-T10 adds diff views: `/diffs` loads
agent versions, fixture sets and recent diffs with independent loading/empty/error+Retry;
create form selects base/candidate version, fixture set and concurrency 1..32, rejects
missing/identical/invalid values client-side, posts `POST /diffs`, shows API error alert
and navigates to `/diffs/:diffId`; detail auto-polls queued/running every 1 s with manual
`Refresh status`, renders pending/failed error-code states, provenance, summary (null as
`—`, never zero), regressions, fixed failures, exclusions, flag-filtered paginated items
with independent retry, and per-case explanation via the single-item API (run links,
latency/cost/tokens, flags/codes/exclusions, Close). New tests: 5 DiffsPage + 7
DiffDetailPage Vitest (45 total), 3 Playwright diff-flow tests (12 total; pending→auto-poll
→case explanation, failed diff, flag filter); build JS 309.53 kB / 93.67 kB gzip.
M5-T11 adds the accessibility pass: `@axe-core/playwright` scans WCAG 2 A/AA + 2.1 A/AA on
`/runs`, `/runs/:id`, `/diffs`, `/diffs/:id`, error/partial/failed states and dark-scheme
runs/diff detail with 0 violations; keyboard-only filter/apply/reset/pagination, diffs
focus order, keyboard case explanation open/close and timeline retry; all seven status
badges have label + glyph (not colour-only); 10 accessibility Playwright tests = 22 total
(5.6 s); manual checklist `console/A11Y_CHECKLIST.md` recorded (limitations: no
screen-reader manual session, no 200%/320 px zoom pass yet, filter remount returns focus
to first control). M5-T12 adds the real two-version RAG compare: thin
`src/agent_platform/workloads/rag.py` (`RagWorkloadRunner`, `RUNNER=rag`, strict version
settings, bounded `answered`/`refused` outcomes, cached index/evaluator, `rag_*` errors,
optional `rag` extra), `rq_worker_class` SimpleWorker on Windows/`RQ_SIMPLE_WORKER`, 7300 s
diff job RQ timeout and preregistered `scripts/run_real_version_diff.py`. Real diff
`3628da47-d6bb-4ca6-92b9-d94a505e2916` on the full 150-question golden set (baseline
`min_overlap=0.3` vs candidate `0.95`): 150/150 compared, 0 excluded, 44 `outcome_changed`
(answered 120 -> 76), 30 unanswerable refused both sides, 0 new/fixed failures, 1
`latency_regression` (single sample), 45 regressions, cost/token sums null with 150
unknown (no LLM calls), ~48.6 s; raw `reports/local/version_diff.json`; 33 new tests = 616
non-integration (611 passed, 5 Windows skips) + 86 integration. M5-T13 adds the static
console service (`console/Dockerfile` Node 22 build -> unprivileged nginx 101 :8080, runtime
`/config.js` entrypoint, SPA fallback + same-origin `/api/` proxy, bundle scan 0 findings),
compose `console` service `8088:8080`, console checks in `scripts/smoke.py` + CI
`compose-smoke` (local `console smoke: ok`), reports `version_diff.md` + `console_e2e.md`
(12/15 complete), ADR 008/009 accepted, design 005 Spec vs reality and M5 gate 8/8; 3 new
smoke tests = 619 non-integration (614 passed, 5 Windows skips) + 86 integration. M6-T01 adds
final compose (healthchecks for postgres/redis/api `/health/ready`/console/worker/diff-worker
RQ registration, one-shot migrate job, opt-in `prometheus` profile scraping `api:8000/metrics`,
named volumes `pgdata`/`redisdata` with AOF/`workspace`/`prometheusdata`, restart policies) and
clean-start evidence (`reports/clean_start.md`: no-cache rebuild 25.7 s + start 18.7 s to all
healthy + smoke 0.8 s = 45.3 s <= 10 min with warm base images; cached 23.1 s + 0.8 s; 6 new
tests = 625 non-integration (620 passed, 5 skips); compose smoke uses EchoRunner recorded as
limitation). M6-T02 audits images: two-stage app `Dockerfile` (`builder` venv -> `runtime`,
`USER 10001:10001`, 11 layers/~353 MB), console Node build -> `nginx-unprivileged`
(`USER 101:101`, 13 layers/~74.6 MB), digest pins for all Dockerfile/compose bases,
`.dockerignore` hardening, `docker history` 0 secret hits (21/34 entries), compose smoke
green with pinned images; supporting `reports/image_audit.md`; 4 new tests = 629
non-integration (624 passed, 5 skips). M6-T03/T04 add `deploy/k8s/` Kustomize manifests
(namespace, ConfigMap, example-generated Secret, postgres/redis StatefulSets with PVCs,
`migrate` Job waiting for postgres then `alembic upgrade head`, api/worker/diff-worker
Deployments with `wait-for-migration` initContainers, probes, requests/limits, non-root
10001/read-only rootfs; console NodePort) verified on kind v0.31.0 single-node K8s v1.35.0:
apply -> steady state 30.6 s, 0 restarts, migrate 1/1, 3 PVCs Bound, smoke exit 0 + console
proxy 200 (`reports/k8s_apply.md`); k3s untested; 5 new tests = 634 non-integration (629
passed, 5 skips). M6-T05 finalizes G1-G5 PR gates: read-only permissions, concurrency
cancel-in-progress, job timeouts 20/25/20/10 min, Linux JUnit skip guard, explicit G5
`fast-regression` job over 8 snapshot/policy/diff test files (local 103 passed + 1 Windows
skip ~3.6 s; `reports/ci_gates.md`); 5 new tests = 639 non-integration (634 passed, 5 skips).
M6-T06 adds `nightly.yml` (cron + dispatch: full workspace benchmark, load 30/50, chaos,
Playwright e2e, artifact summary) and `release.yml` (tag `v*`: tagged images + SHA256SUMS +
release notes from verification matrix + GitHub release); `scripts/nightly_summary.py`; 7 new
tests = 646 non-integration (641 passed, 5 skips). Dispatch run `51566753118` success (all 5
jobs green, artifacts uploaded, ~25.5 min); release dispatch dry-run `51563984567` success
(images packed, no release created; first tag release M6-T13); fixed nightly console build
and AOF Redis chaos expectation (`reports/heavy_ci.md`). M6-T07 fills `docs/SLO.md`
S-01..S-10 from measured reports with explicit `unmeasured` gaps and keeps S-03 POST p95
469.31/695.40 ms missed visible (2 new tests = 648 non-integration, 643 passed, 5 skips).
M6-T08 exercises `docs/RUNBOOK.md` sections 1-8/11-14 with measured outputs, adds
`agent_platform.workspace.verify` CLI, compose `workspace-init` + K8s `fsGroup: 10001`
workspace permission fixes and corrects runbook commands/API-token overclaim (BUG-023/024;
`reports/runbook_exercise.md`; 2 new tests = 650 non-integration, 645 passed, 5 skips).
M6-T09 drills rollback: `APP_TAG` compose image tags + task.ps1/Makefile rollback, previous
tag `v0.1.0-rc.1` redeployed ready 7.91 s, readiness 200, history `1,4` + last id unchanged,
rc.1 smoke ok (`2,8`), rc.2 redeployed 15.27 s with history unchanged; `.gitattributes` pins
`*.sh` LF after Windows CRLF broke the rc.1 console image (BUG-025; `reports/release_review.md`
§1 in progress; 2 new tests = 652 non-integration, 647 passed, 5 skips). M6-T10 reviews
`docs/THREAT_MODEL.md` (28/28 final: 24 mitigated, 4 accepted with reasons TH-10/11/24/26),
accepts ADRs 001-010 + designs 001-006 with Spec vs reality (ADR 010 accepted, ADR 001 and
design 006 §10 filled), lists accepted risks in README limitations (2 doc tests = 654
non-integration, 649 passed, 5 skips; `reports/release_review.md` §2-3). M6-T11 rewrites
README for a 30-second read (not-production-ready status, evidence-at-a-glance table linked to
reports, updated architecture/quickstart/API, accepted-risk limitations, demo section) and adds
`docs/DEMO_SCRIPT.md` (60-90 s scenes: real run, failure/recovery, policy denial, version diff)
and updates CHANGELOG/docs map; test count unchanged (654 non-integration, 649 passed, 5 skips).
M6-T12 records the 87.6 s narrated demo (`docs/demo/demo.mp4`, 2.4 MB + poster) from live
captured output (smoke run, DB outage/recovery, policy-denial audit sample + 19 policy matrix
tests, committed diff report fallback), with synthesized voice-over/captions, honest rendered-
walkthrough note, and links it in README; `reports/release_review.md` §4 complete for demo.
M6-T13 closes the milestone: `reports/final_verification.md` (15/15 gate reports, local 654
non-integration / 86 integration / 45 Vitest / 22 Playwright green, cleanup/secrets audit,
M6 gate 10/10) and `reports/release_review.md` complete; tag `v0.1.0` on the verified commit
release workflow run `51583902850` **succeeded** and published [`v0.1.0`](https://github.com/nhatlong220804/agent-runtime-platform/releases/tag/v0.1.0)
(2026-12-24T12:22:43Z; tagged app/console tarballs 80,224,377 / 21,115,760 B + `SHA256SUMS`,
downloaded hashes verified; release notes with Not-production-ready wording, verification
matrix and known gaps). All milestones complete (95/95 tasks, 6/6 gates). Post-release:
monitor nightly evidence and revisit accepted risks/SLO gaps.

## Non-goals

- Another chat UI, vector store, fine-tuning pipeline or generic agent framework.
- A container orchestrator, distributed consensus store or multi-cloud control plane.
- Kubernetes, a browser console or a new infrastructure dependency before the milestone that
  needs it.
- Production-readiness, high-availability or exactly-once claims without measured evidence.
