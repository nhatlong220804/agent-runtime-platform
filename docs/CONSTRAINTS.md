# Engineering Constraints and Defaults

These are binding defaults, not aspirations. Change one only through an ADR linked from the
affected milestone.

## Runtime and dependencies

| Area | Default | Reason / revisit trigger |
|---|---|---|
| Python | 3.12 locally and in CI | typed SQLAlchemy and FastAPI support |
| API | FastAPI + Pydantic v2 | explicit schemas and generated API docs |
| Persistence | PostgreSQL 16 | relational run history and transactional transitions |
| Test database | SQLite plus explicit PostgreSQL integration tests | fast feedback without pretending dialects are identical |
| Queue | Redis 7 + RQ | small, inspectable queue for run identifiers |
| MCP SDK | `mcp==2.4.0` (exact pin) | thin stdio adapter in `mcp/adapters/stdio.py`; SDK v2 snake_case fields; fake adapter for deterministic tests |
| ORM/migrations | SQLAlchemy 2 + Alembic | explicit transaction boundaries and reproducible schema history |
| API server | Uvicorn | simple ASGI deployment |
| Unit tests | pytest, httpx, freezegun only if needed | avoid unnecessary test frameworks |
| Frontend | React + TypeScript in M5, not before | console is a later vertical slice |
| Deployment | Docker Compose first; kind/Kubernetes in M6 | prove service interaction before orchestration |

## Durability and concurrency

- PostgreSQL, not Redis or process memory, is authoritative for runs and run events.
- Queue messages carry a run UUID, not a mutable full run document.
- Every state transition has one explicit writer and one transaction boundary.
- A database row version or guarded update prevents stale writers from overwriting terminal state.
- An external side effect is outside a database transaction; the design must still make its retry
  behavior auditable. M1's fake runner performs no external side effects.
- Idempotency keys are scoped to the caller-provided agent name and request fingerprint.
  Reusing a key with different input returns `409 idempotency_conflict`.
- Timestamps are UTC; run deadlines are compared using an injectable clock in tests.
- Pagination is bounded; no unbounded `GET /runs` or event response.

## M1 limits

| Setting | Default | Notes |
|---|---:|---|
| `RUN_DEFAULT_TIMEOUT_SECONDS` | 30 | validated input allows 1–3600 |
| `RUN_DEFAULT_MAX_ATTEMPTS` | 3 | total attempts, not retries after the first |
| `RUN_RETRY_BASE_SECONDS` | 1 | exponential backoff with attempt index |
| `RUN_STALE_AFTER_SECONDS` | 60 | recovery candidate, not immediate failure |
| `API_DEFAULT_PAGE_SIZE` | 20 | maximum 100 |
| `RUN_INPUT_MAX_BYTES` | 16 KiB | approximate serialized input budget |
| Worker heartbeat | 5 seconds | meaningful only with a longer-running runner |

## M3 trigger, stream, lease, reaper, tracing and logging defaults

| Setting | Default | Notes |
|---|---:|---|
| `SCHEDULER_ENABLED` | `false` | worker starts the scheduler thread; compose sets `true` |
| `SCHEDULER_TICK_SECONDS` | `1` | scheduler tick interval; lock id is a code constant |
| `WEBHOOK_SECRETS` | `{}` (empty) | JSON object mapping source -> HMAC secret; empty means every source returns 404 |
| Webhook timestamp skew | ±300 s | fixed code constant (`WEBHOOK_TIMESTAMP_SKEW_SECONDS`) |
| `SSE_POLL_MS` | `300` | SSE DB poll interval |
| `SSE_HEARTBEAT_SECONDS` | `15` | `: ping` comment heartbeat interval |
| `HEARTBEAT_SECONDS` | `5` | worker heartbeat interval extending the lease |
| `LEASE_TTL_SECONDS` | `30` | per-attempt lease expiry (lease timestamps use the injectable app clock; worker/DB clock skew recorded as a limitation in design 003 §10) |
| `REAPER_ENABLED` | `false` | worker starts the reaper thread; compose sets `true` |
| `REAPER_TICK_SECONDS` | `1` | reaper tick interval |
| `REAPER_GRACE_SECONDS` | `10` | grace beyond lease expiry before recovery |
| `OTEL_ENABLED` | `false` | enables the OTel SDK tracer provider; compose sets `true`; without an OTLP endpoint spans are local/dropped |
| `LOG_JSON` | `false` | configures API root JSON logging; compose sets `true`; the worker entrypoint always configures JSON logging |
| `RECONCILE_ENABLED` | `false` | worker starts the Redis restart reconciliation thread; compose sets `true` |
| `RECONCILE_TICK_SECONDS` | `5` | reconciler tick interval |
| `RECONCILE_AGE_SECONDS` | `30` | minimum queued age (`now - available_at`) before a run with no queue/scheduled job is re-enqueued; started jobs are ignored |
| RQ delayed retry scheduler | tick 1 s, lock TTL 5 s | every worker runs RetryScheduler (RQ worker uses `with_scheduler=False`); delayed jobs are scheduled at a whole-UTC-second ceiling >= run `available_at` |

## M4 tool governance defaults

| Setting / rule | Default | Notes |
|---|---:|---|
| MCP transports | `stdio`, `streamable_http` | registry validates transport; M4-T04 implements the real `stdio` adapter; HTTP adapter remains planned |
| `env_refs` | `[]` | environment variable names only (pattern `^[A-Za-z_][A-Za-z0-9_]*$`); values read from process env at invocation, never stored in DB/logs |
| Schema capture | JSON-Schema subset | validates object schema, type/type-list, properties, required, items; malformed capture → 422 with no partial rows |
| Schema hash | canonical SHA-256 | over captured input + output schemas (`tool_schema_hash`), key-order independent; stored on `tool_definitions` |
| Server health states | `unknown`, `connected`, `unhealthy` | ping success/discovery success → `connected`; ping false or adapter failure → `unhealthy`; `health_checked_at` recorded |
| Default MCP adapter | `StdioMcpAdapter` | wired in `create_app` when no adapter is injected; per-operation short-lived stdio session + initialize handshake; tests inject `FakeToolAdapter` |
| Tool arguments cap | 16 KiB canonical JSON | code constant `DEFAULT_ARGS_MAX_BYTES`; exceeded → denied `args_too_large` before invoke |
| Tool call replay key | `(run_id, attempt_token, step)` | unique `tool_calls` constraint; second delivery → denied `replay_rejected` without provider call |
| Tool result caps | 256 KiB raw / 32 KiB model | canonical JSON caps (`RAW_RESULT_CAP_BYTES` / `MODEL_RESULT_CAP_BYTES`); over cap → preview wrapper with `truncated=true`; raw/preview never persisted in summary/audit |
| Tool result redaction | sensitive keys + Bearer/Basic + key=value + e-mail | recursive redaction before envelope/summary; cycles/objects/non-finite floats → failed `result_invalid` |
| Policy rule ordering | priority desc, then deny > require_approval > allow, then rule_version desc, then rule id | first matching enabled rule in tool/version scope decides; no match → deny `tool_not_allowed`; audit stores `policy_rule_id`/`rule_version` |
| Policy conditions | `risk_class`, `arg_keys`, `arg_equals`, `arg_max_length` | all present predicates ANDed; literal JSON values; unknown/malformed condition or effect → `policy_unavailable` fail-closed deny before provider call |
| Policy rule versions | per `(tool_name, tool_version)` scope, starting at 1 | `POST /policies` creates next version; `PATCH /policies/{id}` inserts new version row + disables old in one transaction; identical PATCH no-op; unknown 404 `policy_rule_not_found` |
| Policy error handling | fail closed | `PolicyService` catches rule lookup/evaluation errors → deny `policy_unavailable` (no provider call, audited) |
| Approval TTL | `86_400` s (`APPROVAL_TTL_SECONDS`) | `require_approval` creates a pending approval with `expires_at = now + APPROVAL_TTL_SECONDS`, `awaiting_approval` tool call, run `blocked` (lease released, `attempt_token` kept), `approval.requested` event, 202 response, no provider call |
| Approval binding | `(run_id, attempt_token, tool_call_id)`, one row per tool call | `approvals.tool_call_id` unique; statuses pending/approved/denied/expired/stale; one-time `used_at`/`used_by_tool_call_id` guard columns; lost suspend race marks `stale` and denies `run_not_running` (409) |
| Approval decision | `POST /approvals/{id}/decide` guarded `pending -> approved\|denied` | identical repeat returns stored decision and re-enqueues resume (duplicate jobs safe); conflict 409 `decision_conflict`; expiry/stale persist status and return 409 `approval_expired`/`approval_stale`; 404 `approval_not_found`; 422 validation; successful decision writes audit `approval.decide`; `consume` atomically sets `used_at` once (replay 409 `approval_replayed`); approve enqueues `process_resume_job(run_id, approval_id)` |
| Approval resume | guarded `blocked -> running` with the same `attempt_token` and persisted `runs.state.step_cursor` | `claim_resume` requires blocked + matching approval_id, reacquires lease, resets deadline, emits `run.resumed`; duplicate resume jobs skip; `ToolCallingRunner` restarts at saved step; gateway resumes `awaiting_approval` call only for identical tool/version/args_hash, consumes approval once, executes once, advances `step_cursor` to step+1 clearing pending ids; changed args `replay_rejected`; expired/stale/replayed deny 409 and fail run; normal `claim()` never takes blocked runs |
| Model budgets | `MODEL_TOKENS_IN_LIMIT=8000`, `MODEL_TOKENS_OUT_LIMIT=4000`, `MODEL_COST_LIMIT_USD=0` | budget row initialized from settings (`run_budgets`); pre-check refuses `budget_exceeded` (detail tokens_in_limit/tokens_out_limit/cost_limit_usd) before provider call; post-accounting adds exact usage/cost atomically; `overruns` +1 once per call exceeding any limit; full usage still recorded |
| Model pricing / unknown usage | `MODEL_PRICING_JSON`; default table `local-free-v1` USD per 1k tokens, 6dp quantized | `pricing_version` stored on every `model_calls` row; price changes never rewrite historical rows; missing token data → `tokens_unknown=true`, `cost_usd=NULL` (never zero), no budget usage/overrun delta |
| Model gateway wrapper | default fake provider; `MODEL_PROVIDER_URL` switches to OpenAI-compatible `/chat/completions`; `MODEL_PROVIDER_API_KEY` env-only; `MODEL_PROVIDER_TIMEOUT_SECONDS=30` | input estimate 4 UTF-8 bytes/token; requested `max_output_tokens` 1..100000; pre-check tokens in/out + estimated cost; outcomes `succeeded`/`budget_exceeded` (pre-call called=false or post-call overrun=true text withheld)/`tokens_unknown` (text returned, cost NULL)/`provider_error` (safe detail, no raw exception) |
| Budget read API | `GET /runs/{id}/budget` | lazily creates budget defaults; returns limits, used, remaining clamped at 0, `overruns`, per-limit exceeded flags; USD fields are 6-decimal strings; unknown run 404 `run_not_found` |
| RAG workload tools (`RagToolAdapter`) | `search_policy`: query 1-512 chars, filters doc_id/title, `k` 1..10, 5 s deadline; `query_sql`: sql 1-2048 chars, allowlisted tables, 200-row LIMIT clamp, 3 s statement deadline | both `risk_class=read_only`, discovered with schemas and invoked through the gateway; `search_policy` returns deterministic citations + text as untrusted data; `query_sql` reuses the `mcp-sql-agent` guard adapted into `mcp/adapters/sql_guard.py` (single SELECT/WITH, `mode=ro` + `query_only`, authorizer, allowlist, clamped LIMIT) and returns typed `query_rejected`/`query_failed` errors; default adapter stays `StdioMcpAdapter` unless `RagToolAdapter` is injected |
| Tool call timeouts | default 10 s (`DEFAULT_TOOL_TIMEOUT_SECONDS`); per-tool `search_policy` 5 s, `query_sql` 3 s (`DEFAULT_TOOL_TIMEOUTS`) | timeout values validated positive <=120 s; adapter invocation runs in a bounded future; timeout -> outcome `failed`, reason/envelope `timeout`, audit decision `error` (a timed-out worker thread may finish later; SQLite statement deadlines terminate queries) |
| Tool-call history API | `GET /runs/{id}/tool-calls` | `{run_id, items, count}` ordered by step/id; exposes id/run/attempt/step/tool/version/args_hash/args_summary (keys+size)/status/policy rule id/version/effect/reason/error/timestamps/latency/output_bytes/result_summary compact/audit_id/approval_id; no raw output or arguments; summaries sanitised at read time; unknown/malformed run 404 `run_not_found`; empty run -> empty items |
| Audit query API | `GET /audit?run_id=` | optional run filter (unknown/malformed -> 404 `run_not_found`); `{items, count}` sorted `(ts, id)`; fields id/ts/actor/run_id/attempt_token/action/tool_name/tool_version/decision/reason_code/approval_id/latency_ms/meta; read-time redaction via `redact_text`/`sanitize_fields` (sensitive keys -> `[REDACTED]`, Bearer/key=value/e-mail redacted); no raw bodies; unpaginated in M4 (recorded limitation) |
| Tool rate limit | `TOOL_MAX_CALLS_PER_RUN=20` (default; `Settings.tool_max_calls_per_run`, `ToolGateway.max_calls_per_tool_per_run`) | per `(run_id, tool_name)` admitted-call count over existing `tool_calls` (statuses `awaiting_approval`/`running`/`succeeded`/`failed`/`timeout`); over-limit calls denied `rate_limited` before provider/approval, tool_call status `budget_exceeded`, audit deny with matched policy rule/version, no queue enqueue; invalid limits rejected; best-effort per-process check (not a distributed atomic quota; cross-run quotas out of scope) |
| Adversarial matrix suite | `tests/adversarial/` | every design-004 §5.7 row is a named `test_matrix_*` test (17 non-integration + 1 PostgreSQL concurrent-decide integration); supporting latency/audit tests `test_report_*`; report `reports/policy_adversarial.md` expected vs actual 18/18, policy latency <10 ms budget |
| Prompt-injection real workload test | `tests/adversarial/test_prompt_injection_workload.py` | real `RagToolAdapter.search_policy` over SQLite policy corpus containing injection instruction: text returned as untrusted data; policy rules/approvals/events/queue unchanged; follow-on `query_sql` denied `tool_not_allowed` before adapter; SQLite rows unchanged; audit allow then deny |
| Model cost evidence sample | `scripts/model_cost_sample.py` + `reports/model_cost.md`; deterministic `FakeModelProvider`, pricing `v1` USD/1k input 1.0 / output 2.0, 6dp quantize | 8 deterministic scenarios (byte-identical JSON): inside budget exact cost; pre-check refusals call provider 0 times; post overrun records full usage/cost, withholds text, `overruns=1`; missing/partial usage `tokens_unknown=true`, cost NULL, budget unchanged; no paid real-provider call (HTTP provider contract tested via MockTransport); raw `reports/local/model_cost.json` gitignored |

## M5 version diff + console defaults

| Setting / rule | Default | Notes |
|---|---|---|
| Agent version immutability | PostgreSQL trigger `trg_agent_versions_immutable` | UPDATE/DELETE on `agent_versions` rejected (`23514`); create a new version instead; unique `(agent_id, version)`; versions expose no mutation routes (PUT/PATCH/DELETE -> 405) |
| Registry tables | migration `0010_m5_registry` | `agents` (unique name), `agent_versions`, `fixture_sets` (`hash` content hash), `fixtures` (unique `(set_id, name)`), `diff_jobs` (status `queued|running|succeeded|failed`), `diff_items` (unique `(diff_id, fixture_id)`, JSONB flags/explanation codes, nullable cost/tokens/outcomes, exclusion fields), nullable `runs.agent_version_id` FK set null |
| Diff item run ids | UUID nullable, no FK | Missing/invalid runs are explicit exclusions (`excluded_side`/`exclusion_reason`), never silent zero-success rows |
| Agent version API (M5-T02) | `POST /agents/{name}/versions`, `GET /agents/{name}/versions`, `GET /agent-versions/{id}` | POST 201 returns `id, agent_id, agent_name, version, model, prompt_ref, tools, settings, config_hash, created_at`; duplicate `(agent_id, version)` -> 409 `version_exists` even with identical body; list `{items, count}` ordered `(created_at, version, id)`, unknown agent 404 `agent_not_found`; unknown/malformed version id 404 `agent_version_not_found`; no PUT/PATCH/DELETE (405) |
| Version config hash | `sha256(canonical_json({version, model, prompt_ref, tools, settings}))` | Tools stored sorted by `(name, version)` and limited to 64 refs; settings must be a JSON object <= 16 KiB canonical JSON, no NaN/Infinity; object key order irrelevant; same semantic config -> same hash (agent name is not part of the hash) |
| Prompt reference convention | `sha256:<64 lowercase hex>` | `prompt_ref_for_text` hashes UTF-8 prompt text; only the reference is stored, never prompt text; other forms (plain text, uppercase hex, wrong length) -> 422 |
| Tool list references | exactly `{name, version}` | Each reference must match an M4 `tool_definitions` row (`find_tool_definition`); unknown tool/version -> 422 `tool_reference_unknown`; duplicate refs or extra fields -> 422; failed create leaves no agent row |
| Fixture-set API (M5-T03) | `POST /fixture-sets`, `GET /fixture-sets`, `GET /fixture-sets/{id}` | POST 201 metadata (`id, name, source, item_count, hash, created_at`) from explicit `{name, source?, items: [{name, payload}]}` (source default `explicit`) or `{name, generator: rag_golden_set, subset}` (source `rag-banking-assistant`; modes mutually exclusive); explicit payloads JSON objects <=16 KiB canonical JSON, max 5,000 items, unique names <=200 chars; GET detail returns metadata + `items` page ordered by fixture name, `limit` (default 20, max 100), `offset >= 0`, `count` = total; unknown/malformed id 404 `fixture_set_not_found`; invalid modes/fields 422 |
| Fixture-set content hash | `sha256(canonical_json(sorted [{name, payload}] by name))` | Set name, source, row ids, timestamps and input item order are excluded; same items -> same hash; hash changes iff an item name or payload changes; per-fixture `payload_hash = sha256(canonical_json(payload))`; sets are immutable evidence (create a new set for changed items) |
| Golden fixture source (M5-T03) | `projects/02-rag-agent/eval/golden.jsonl` (golden v2, 150 questions per ADR 007) | Vendored LF-normalized snapshot `src/agent_platform/fixtures/data/rag_banking_golden_v2.jsonl` (SHA-256 `e434d01cc65e482eeb8712b9927b8d03333c065974c293741e52abc4c88df0bb`), packaged in the wheel and overridable via `path=`/`RAG_GOLDEN_PATH`; rows named `q-001`... by source line; subsets `all` (150), `smoke` (fixed q-001, q-003, q-006, q-013, q-016), `dev` (120), `held-out` (30), `answerable` (120), `unanswerable` (30); blank/invalid JSONL or missing/blank `question` -> 422 |
| Golden seed script | `scripts/seed_fixtures.py` | Idempotent by fixture-set content hash (`find_fixture_set_by_hash`); `--dry-run` prints plan (count/hash/sample names), `--subset`, `--path`, `--name`; repeats return the existing set with `created: false` |
| Diff job API (M5-T04) | `POST /diffs`, `GET /diffs?status=`, `GET /diffs/{id}` | POST 202 `{diff_id, status: "queued"}`; validates base/candidate version (404 `agent_version_not_found`), fixture set (404 `fixture_set_not_found`) and settings: only `concurrency` (default 4, 1..32), `timeout_seconds` (default `RUN_DEFAULT_TIMEOUT_SECONDS`, 1..3600), `max_attempts` (default `RUN_DEFAULT_MAX_ATTEMPTS`, 1..10), `wait_timeout_seconds` (default `DIFF_DEFAULT_WAIT_TIMEOUT_SECONDS`, 1..7200); unknown keys/values 422 `invalid_request`; unknown/malformed diff 404 `diff_not_found`; unknown status filter 422; queue failure 503 `queue_unavailable` leaves job queued |
| Diff job worker (M5-T04) | RQ queue `diffs`, `python -m agent_platform.diff.worker`, `DIFF_WORKER_ENABLED=true` (compose service `diff-worker`) | Guarded atomic `queued -> running` (one winner), `running -> succeeded|failed` only; creates base + candidate run per fixture with `trigger_type=diff`, `runs.agent_version_id` linked, deterministic `diff:<diff_id>:<base|candidate>:<fixture_id>` idempotency keys and identical timeout/max_attempts; dispatches on `runs` queue with bounded concurrency alternating base/candidate order; waits until terminal or bound; non-terminal runs at bound are cancelled and recorded as `base_timeout`/`candidate_timeout` exclusions; persists `diff_items` run links and job `summary`/`provenance`; failed codes `base_run_failures` (no base succeeded), `candidate_run_failures` (no candidate succeeded), `queue_unavailable`, `base_version_not_found`/`candidate_version_not_found`/`fixture_set_not_found`/`fixture_set_empty`; partial side failures still `succeeded` with failed links retained; duplicate delivery skipped |
| Diff runs trigger type | `trigger_type="diff"` | Diff-created runs use trigger type `diff` and expose nullable `agent_version_id` in `RunOut`; API `POST /runs` still only accepts `trigger_type` `api`/`chat`; diff runs use idempotency keys scoped to the diff job + side + fixture |
| Paired comparison (M5-T05) | `diff/compare.py` wired into `DiffWorker` | Outcomes normalize to `answered`/`refused`/`failed`/`timed_out`/`cancelled`/`unknown` (`succeeded` without explicit outcome = `answered`; unknown/invalid outcome becomes an explicit `invalid_outcome` exclusion); latency from run start/finish; tokens/cost summed from `model_calls`, absent/partial/`tokens_unknown` stays `null` (never zero). Flags: `outcome_changed` always when classes differ; `new_failure` base `answered`/`refused` -> candidate `failed`/`timed_out`; `fixed_failure` inverse; `latency_regression` when `delta_ms >= max(50, 20% of base)` on completed `answered`/`refused` pairs (inclusive); `cost_delta` positive cost increase. Explanation codes include `latency_uncontrolled`, `latency_unknown`, `cost_unknown`, `tokens_unknown`. Differing base/candidate concurrency marks the diff uncontrolled and suppresses latency flags. Summary keys: `n_fixtures`, `compared`, `excluded`, `outcome_changed`, `new_failure`, `fixed_failure`, `latency_regression`, `cost_delta_sum` (6dp string), `tokens_in_sum`, `tokens_out_sum` (paired candidate-minus-base), `unknown_cost_n`, `unknown_tokens_n`, `answered_base`, `answered_candidate`, `base_succeeded`, `candidate_succeeded`, `deadline_reached`; unknown compared pair makes the affected sum `null`. Provenance adds `concurrency_base`, `concurrency_candidate`, `uncontrolled`, `latency_threshold` |
| Diff detail API (M5-T06) | `GET /diffs/{id}`, `GET /diffs` | Returns persisted summary/provenance plus `exclusions` (`fixture_id`, `side`, `reason`), `regressions` and `fixed_failures` (`fixture_id`, `flags`, `explanation_codes`); fixed-failure-only items are listed under `fixed_failures` not `regressions`; pending/failed jobs without items return empty lists |
| Diff items API (M5-T06) | `GET /diffs/{id}/items`, `GET /diffs/{id}/items/{fixture}` | Paginated `{items, limit, offset, count}` ordered by fixture name/id (limit default 20, max 100, `offset >= 0`, `flag` filter over `outcome_changed|new_failure|fixed_failure|latency_regression|cost_delta`, count = filtered total); per-item row includes fixture_id/name, base/candidate run ids, outcomes, nullable latency, cost 6dp string or null, tokens or null, flags, explanation codes and exclusion fields; single item accepts fixture id or name; unknown diff 404 `diff_not_found`, unknown item 404 `diff_item_not_found`, invalid flag/limit/offset 422 `invalid_request` |
| Console scaffold (M5-T07) | `console/` Vite 7 + React 19 + TS 5.9 + ESLint 9 + Vitest 5 | Runtime config loaded from `/config.js` (`window.__CONSOLE_CONFIG__`): `apiBaseUrl` required/normalized, `apiToken` optional string, no secret in build, malformed config -> error screen; typed `ApiClient` (`src/api/`) with `ApiError` envelope mapping, bearer header when token set, query builder, JSON POST, abort propagation; layout shell routes `/runs`, `/runs/:runId`, `/diffs`, `/diffs/:diffId`, `/` -> `/runs`, not-found; accessible skip link/nav/main/footer showing API base only; commands `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`; CI `lint-test` runs all four |
| Runs list + trigger filter (M5-T08) | `GET /runs?trigger_type=`, console `/runs` | `trigger_type` accepts only `api|chat|cron|webhook|diff` (unknown 422 `invalid_request`) and combines with `status`/`agent_name`; console filters are URL-synced (`status`/`agent`/`trigger`/`offset`, limit 20), Apply resets offset and Reset clears, Previous/Next bounds from filtered `count`; loading/empty/error states distinct (error shows API code/message + Retry), stale requests aborted, status badges have text + glyph + tone (non-colour-only), untrusted names rendered as text; Playwright e2e `e2e/runs-list.spec.ts` uses deterministic `e2e/server.mjs` (no DB/Python needed); CI installs Chromium and runs `npm run e2e` |
| Run detail (M5-T09) | console `/runs/:runId`; `GET /runs/{id}`, `/events?limit=&after_seq=`, `/tool-calls` | Fetches run, event history and tool calls independently; events loop `after_seq` cursor pages, dedupe and sort strictly ascending by `seq`; summary shows status, agent/version, trigger, attempt/max, error class (`None` if absent), error message, trace id and UTC timestamps; timeline is an ordered list (`aria-label="Event timeline"`, `data-seq`) with `from → to`, attempt, code/message, time; tool calls are a compact table (step, tool+version, status, policy effect/reason, latency, output bytes, error) that never renders raw `result_summary`, `args_summary` or run `output`; each section has loading/empty/error+Retry so partial failure keeps summary + tool calls; `Back to runs` breadcrumb is the first tab stop; 6 component + 2 helper Vitest tests and 4 Playwright tests (shuffled timeline order, partial retry, unknown run, keyboard Tab/Enter) |
| Diff views (M5-T10) | console `/diffs`, `/diffs/:diffId`; `GET /agents/{name}/versions`, `/fixture-sets`, `POST/GET /diffs`, `GET /diffs/{id}`, `/items?limit=&offset=&flag=`, `/items/{fixture}` | `/diffs` loads versions for the agent name, fixture sets and recent diffs independently with loading/empty/error+Retry; create form picks base version, candidate version, fixture set and concurrency 1..32 (default 4), rejects missing/identical/invalid values client-side, posts `{base_version_id, candidate_version_id, fixture_set_id, settings:{concurrency}}`, shows API error alert with code/message and navigates to `/diffs/{diff_id}`; `/diffs/:diffId` loads `GET /diffs/{id}` and auto-polls every 1 s while queued/running (plus `Refresh status`), pending panel says results arrive when worker finishes, failed shows alert with `error_code` and no summary/items, load errors have Retry; succeeded shows provenance (config hashes, fixture hash, concurrency sides, uncontrolled, latency threshold `min_ms / relative_percent`, environment runner, timeout/max attempts, timestamps), summary over all design keys with null as `—` (never zero-filled), regressions, separate fixed failures, exclusions (empty messages), paginated items (`limit=20`, flag filter resets offset, Previous/Next, `Showing X–Y of Z items`, independent error+Retry), and a per-case explanation panel fetched from the single-item endpoint (outcomes, base/candidate run links to `/runs/:id`, latency, cost, tokens `in X / out Y`, flags, codes, exclusion fields, Close); 12 new Vitest (45 total) + 3 Playwright diff-flow tests (12 total) |
| Accessibility pass (M5-T11) | `console/e2e/accessibility.spec.ts`, `console/A11Y_CHECKLIST.md` | `@axe-core/playwright` WCAG 2 A/AA + 2.1 A/AA scans with 0 violations on `/runs`, `/runs/:runId`, `/diffs`, `/diffs/:diffId`, error/partial/failed states and dark-scheme runs/diff detail; every `.status-badge` has non-empty label + `aria-hidden` glyph; keyboard-only filter/apply/reset/pagination and diffs focus order; keyboard open/close case explanation and retry timeline; manual checklist records labels, landmarks, focus order, contrast, non-colour cues and limitations (no screen-reader manual session, no 200%/320 px zoom pass yet, filter remount focus, no trap); 10 accessibility Playwright tests = 22 total |
| RAG workload adapter + real compare (M5-T12) | `workloads/rag.py`, `scripts/run_real_version_diff.py`, `service/queue.py`, `config.py` | `RUNNER=rag` thin adapter over sibling RAG `ExtractiveAnswerer`: strict version settings (`workload=rag-banking-assistant`, chunking `fixed|heading` size/overlap, `retrieval_k` 1..20, `min_overlap` 0..1; unknown keys fail closed), bounded output (answer 2000 chars, 20 citations), explicit `answered`/`refused`, error codes `rag_version_missing`/`rag_config_invalid`/`rag_input_invalid`/`rag_evaluator_unavailable`/`rag_workload_error`/`rag_invalid_result`; cached evaluator/index per process; optional `rag` extra and `RAG_PROJECT_PATH`; RQ `SimpleWorker` on Windows or `RQ_SIMPLE_WORKER=true` (forking `Worker` otherwise); diff job RQ timeout 7300 s; preregistered real diff `3628da47-d6bb-4ca6-92b9-d94a505e2916` on 150-item golden set: 150/150 compared, 0 excluded, 44 `outcome_changed` (answered 120 -> 76), 30 unanswerable refused, 0 new/fixed failures, 1 `latency_regression` (q-057 31 -> 97 ms, single sample), 45 regressions, cost/tokens null with 150 unknown; 33 new tests (616 non-integration, 611 passed + 5 Windows skips; 86 integration) |
| Static console service + compose smoke (M5-T13) | `console/Dockerfile`, `console/nginx.conf`, `console/docker-entrypoint.d/40-console-config.sh`, `console/scripts/check-bundle.mjs`, `docker-compose.yml` (`console`), `scripts/smoke.py` (`check_console`), `.github/workflows/ci.yml` (`compose-smoke`) | Multi-stage Node 22 build (`npm ci` + `npm run build` incl. bundle scan 4 dist files / 28 source files / 0 secret-HTML findings) served by `nginxinc/nginx-unprivileged:1.27-alpine` as uid/gid 101 on port 8080; runtime `/config.js` escaped from `CONSOLE_API_BASE_URL` (default `/api`) and `CONSOLE_API_TOKEN` (empty default, never baked); SPA fallback, `/config.js` no-store, immutable `/assets/`, same-origin `/api/` proxy to `api:8000`, security headers, `/healthz`; compose `console` on `8088:8080` depends on API healthy; smoke checks healthz, HTML shell, config, built asset, proxy `/api/health/live` and forbidden secret/URL patterns; local compose smoke passed (`console smoke: ok`); 3 new unit tests => 619 non-integration (614 passed, 5 Windows skips) / 86 integration; console 45 Vitest + 22 Playwright unchanged |

## Security

- `.env` and service credentials are ignored; `.env.example` documents names only.
- Production containers use a non-root user. Docker socket mounting is not an M1 requirement
  and is assessed as a privileged boundary in M2 before implementation.
- No untrusted code executes inside the API process. M1 uses only an inert `EchoRunner`.
- Tool arguments and logs must not implicitly trust prompt text or emit secret values.
- Frontend output is escaped by the framework; dangerous HTML injection is prohibited.

## Local environment reality

Docker was not available on the development machine when M1 began. Local unit/API tests
therefore run with in-memory repository/queue doubles. PostgreSQL, Redis and Compose checks are
kept as separate integration jobs and must not be described as locally verified until their
logs exist.

**Update 2026-12-17:** Docker Desktop 4.103.0 (Engine 29.10.2, Compose v5.8.1, WSL2 backend) is
now installed on the development machine. The M1 compose stack, smoke run and 201/200/409
transcript were repeated locally and passed (`reports/m1-verification.md` §1a); host and Docker
VM limits are recorded in `reports/m2-environment.md`. Unit/API tests still use in-memory
adapters; PostgreSQL/Redis integration tests remain a separate CI job (or a local run against
services, which must be recorded before being claimed).

## Performance evidence

- Every benchmark records hardware, OS, run count, file count/size distribution, cache state,
  warm-up, baseline, and implementation revision.
- Percentiles are computed from raw samples retained in machine-readable form.
- A speedup claim must name its baseline. Absolute numbers from different machines are not mixed.
- Correctness of snapshot manifests and run state is checked before benchmark timings.

## Cost

- Default local execution requires no paid LLM API.
- Model calls are not introduced before M4; costs are logged per run once they exist.
- CI jobs with real services remain short and deterministic; expensive load tests run separately.
