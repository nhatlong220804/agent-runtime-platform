# Glossary

Terms used consistently across designs, milestones, reports and code.

| Term | Meaning in this repository |
|---|---|
| **Run** | One durable execution record of an agent version for one input. Has an id (UUID), status, attempt count and history. |
| **Attempt** | One claim/execution of a run by a worker. `attempt` counts actual starts (1..max_attempts). A retry creates a new attempt of the same run. |
| **Attempt token** | UUID minted on each claim (M3) and stored on the run row. Every write by that worker is guarded on it; a stale token is fenced. |
| **Lease** | Time window during which a worker owns a running attempt (`lease_expires_at`, extended by heartbeats). Expired lease → reaper recovery. |
| **Heartbeat** | Periodic guarded update by the worker while executing an attempt; extends the lease. Not proof of success. |
| **Fencing** | Using the attempt token so an old worker whose attempt was recovered cannot write events or terminal state afterwards. |
| **Reaper** | Process (any worker role) that finds runs with expired leases and requeues or fails them by policy, emitting `run.recovered`. |
| **Recovery** | Action of the reaper on a stale running attempt: requeue with backoff if attempts remain, else terminal `failed` (or `cancelled` if a cancel was requested). |
| **Idempotency key** | Client header on `POST /runs` (8..128 chars). Scoped to caller agent + request fingerprint; replay returns the original run; conflicting body → 409. |
| **Trigger type** | `api`, `cron`, `webhook`, `chat`. Part of the run row; one shared run contract. |
| **Trigger key** | Deterministic key for a logical trigger event (cron slot, webhook delivery, chat key). Unique partial index on `runs(trigger_key)` prevents duplicates. |
| **Event (`run_events`)** | Persisted, ordered (per-run `seq`) state change or milestone. Source of truth for run history; SSE and the console derive from it. |
| **SSE** | Server-Sent Events. Presentation stream of persisted events; `Last-Event-ID` replays from `seq`; never the authority. |
| **EchoRunner** | M1 inert deterministic runner used only to exercise the control plane. Not a real agent. |
| **Sandbox** | M2 per-run Docker container with non-root user, limits, read-only rootfs where supported, network none, no Docker socket exposure. |
| **Workspace store** | M2 content-addressed blob store + manifests. `blobs/sha256/<first2>/<hash>` and `manifests/<run_id>/<attempt>.json`. |
| **Manifest** | Versioned JSON mapping workspace paths to blob hashes/types/modes/symlink targets, plus stats. Deterministic ordering; unknown schema version rejected. |
| **CAS** | Content-Addressed Storage — blobs keyed by SHA-256 of content. |
| **Dedup ratio** | `1 - unique_blobs / files` for a dataset. A property of the data, not a performance claim. |
| **Baseline** | The named comparison point for a performance claim: naive filesystem copy or tar in M2; same-run baseline for CI regression checks. |
| **MCP** | Model Context Protocol. Tools are registered with server, name, version, schema; the gateway is the only invocation path (M4). |
| **Tool gateway** | M4 single path: resolve → validate args → ownership → policy decision → approval/budget → invoke → validate/truncate/redact → audit. |
| **Policy rule** | Row with effect `allow`, `deny`, `require_approval`, priority and conditions (`risk_class`, `arg_keys`, `arg_equals`, `arg_max_length`; ANDed as data); evaluated in fixed order; first matching enabled rule decides; higher priority first, then deny > require_approval > allow, higher rule version, rule id; no match denies. |
| **Fail closed** | A policy/authorization service error denies a privileged action rather than allowing it. |
| **Approval** | One-time decision row bound to `(run_id, attempt_token, tool_call_id)` with expiry and `used_at`. Transitions `pending → approved|denied`; may become `stale`/`expired`; `decide` is idempotent for the same decision, conflicts for a different one; `consume` atomically uses it once. |
| **Blocked** | Run status in M4 when a tool call requires approval. Holds no worker slot; an approved decision enqueues a resume job that re-enters the same `attempt_token` at the persisted step cursor (`run.resumed`). |
| **Budget** | Per-run limits: tokens in/out, cost (USD), tool call timeout, result size caps. Pre-checked where possible, post-accounted always. |
| **Pricing version** | Label of the pricing config used for a `model_calls` cost row, so cost numbers reproduce after prices change. |
| **`tokens_unknown`** | Flag set when a provider gives no usage data; cost is null, never zero. |
| **Tool result envelope** | Typed wrapper for every tool call: status, tool name/version, data, error code, output count/bytes, latency, truncated. `data` is untrusted data. |
| **Prompt injection** | Malicious instruction text inside tool output/documents. Treated as data; must not change policy, approvals or trigger follow-on calls. Verified with real `search_policy` output in `tests/adversarial/test_prompt_injection_workload.py` (M4-T16). |
| **Run budget** | Per-run token in/out and USD cost limits with used counters and `overruns`; pre-check refuses `budget_exceeded`, post-accounting records actual usage and overruns. |
| **tokens_unknown** | `model_calls` flag when provider usage data is missing; `cost_usd` is NULL (never zero) and budget usage is not changed. |
| **Model gateway** | Wrapper around model providers: pre-check input/output/cost budgets, invoke fake or OpenAI-compatible HTTP provider, post-account exact usage; returns `succeeded`/`budget_exceeded`/`tokens_unknown`/`provider_error`. |
| **Model cost sample** | `scripts/model_cost_sample.py`: deterministic 8-scenario `FakeModelProvider` run (pricing `v1`, pre-check refusals, post overruns, unknown usage) backing `reports/model_cost.md`; no paid API call. |
| **search_policy tool** | Read-only RAG workload tool (M4-T13): deterministic lexical policy-document search with `query` 1-512 chars, `k` 1..10, optional `doc_id`/`title` filter, 5 s deadline; returns `results` and `citations`; text is untrusted data. |
| **query_sql tool** | Read-only RAG workload tool (M4-T13): single SELECT/WITH over allowlisted SQLite tables through the `mcp-sql-agent`-derived guard, `mode=ro` + authorizer, mandatory clamped LIMIT (200 default), sql 1-2048 chars, 3 s statement deadline; typed `query_rejected`/`query_failed` errors. |
| **RagToolAdapter** | In-process `ToolAdapter` exposing `search_policy` and `query_sql`; discovered with schemas (`risk_class=read_only`) and called only via the gateway. |
| **Tool-call history** | Read-only `GET /runs/{id}/tool-calls` view of persisted calls: status, policy rule id/version/effect, latency, policy decision, approval binding and compact summaries; no raw output/arguments. |
| **Audit query** | Read-only `GET /audit?run_id=` view of sanitised `audit_events`: actor, run, attempt, action, tool/version, decision, reason_code, approval_id, latency and sanitised meta; sensitive keys/credentials/e-mail redacted at read time. |
| **Tool rate limit** | Per-`(run, tool)` admitted-call budget (`TOOL_MAX_CALLS_PER_RUN`, default 20): over-limit calls are denied `rate_limited` with tool_call `budget_exceeded` and audit deny before provider invocation; no queue enqueue. Best-effort per process, not a distributed quota. |
| **Adversarial matrix** | Named tests in `tests/adversarial/` mapping each design-004 §5.7 threat row to expected vs actual outcome, recorded in `reports/policy_adversarial.md`. |
| **Agent version** | M5 immutable config row (`version`, `model`, `prompt_ref`, `tools`, `settings`) with `config_hash = sha256(canonical JSON of {version, model, prompt_ref, tools, settings})`; `POST/GET /agents/{name}/versions`, `GET /agent-versions/{id}`; duplicate `(agent, version)` -> 409 `version_exists`; PostgreSQL trigger `trg_agent_versions_immutable` rejects UPDATE/DELETE (create a new version instead); migration `0010_m5_registry`. |
| **Prompt reference** | Content-addressed `prompt_ref` = `sha256:<64 lowercase hex>` over UTF-8 prompt text (`prompt_ref_for_text`); only the reference is stored, prompt text is not persisted; other forms are rejected 422 (M5-T02). |
| **Fixture set** | M5 named, content-hashed collection of immutable fixtures (`fixture_sets` + `fixtures`). `POST /fixture-sets` from explicit `{name, source?, items: [{name, payload}]}` or `{generator: rag_golden_set, subset}`; `GET /fixture-sets/{id}` returns paginated items. `fixture_set_hash = sha256(canonical_json(sorted [{name, payload}] by name))`, so hash changes iff items change; same items -> same hash (M5-T03). |
| **Golden fixture set** | The RAG project's golden v2 question set, 150 questions in `projects/02-rag-agent/eval/golden.jsonl` (ADR 007 in that project; the earlier 130-question set was v1). Vendored snapshot `src/agent_platform/fixtures/data/rag_banking_golden_v2.jsonl` (SHA-256 `e434d01c...`), loaded as fixtures `q-001`...; subsets `all`, `smoke`, `dev`, `held-out`, `answerable`, `unanswerable` (M5-T03). |
| **Smoke fixture subset** | Deterministic 5-row golden subset `q-001, q-003, q-006, q-013, q-016` (positions 0, 2, 5, 12, 15) used for fast tests and seed dry-runs (M5-T03). |
| **Diff job** | M5 async comparison job (`diff_jobs`) with status `queued -> running -> succeeded | failed`, settings (concurrency, timeout_seconds, max_attempts, wait_timeout_seconds), summary and provenance. Created by `POST /diffs` (202) on RQ queue `diffs`, run by the dedicated diff worker; creates base/candidate runs per fixture linked via `runs.agent_version_id` with trigger type `diff` (M5-T04); `GET /diffs/{id}` returns persisted summary/provenance plus exclusions/regressions/fixed_failures (M5-T06). |
| **Diff item** | Per-fixture row (`diff_items`, unique `(diff_id, fixture_id)`) holding base/candidate run ids, outcomes, latency, nullable cost/tokens, flags, explanation codes and explicit exclusion side/reason; M5-T04 persists run links and timeout exclusions (`base_timeout`/`candidate_timeout`) rather than zeros; M5-T05 fills comparison fields (`answered`/`refused`/`failed`/`timed_out`/`cancelled`/`unknown`, flags `outcome_changed`/`new_failure`/`fixed_failure`/`latency_regression`/`cost_delta`, unknown stays null, invalid outcome = `invalid_outcome` exclusion); M5-T06 exposes paginated/filterable `GET /diffs/{id}/items` and single item by fixture id/name (cost 6dp strings, nullable metrics, `diff_item_not_found` 404). |
| **Fixture set** | M5 named, versioned, content-hashed list of inputs (from `rag-banking-assistant` golden set + small deterministic fixtures). |
| **Diff job** | M5 async job comparing base and candidate versions on the same fixture set: paired per-case rows, summary, exclusions, provenance. |
| **Outcome class** | Normalised run result: `answered`, `refused`, `failed`, `timed_out`, `cancelled`, `unknown`. |
| **Regression flag** | `new_failure` (base completed -> candidate `failed`/`timed_out`), `fixed_failure` (inverse), `outcome_changed` (always when classes differ), `latency_regression` (`delta >= max(50 ms, 20% of base)` on completed pairs), `cost_delta` (positive cost increase), plus explicit exclusions; explanation codes add `latency_uncontrolled`, `latency_unknown`, `cost_unknown`, `tokens_unknown`, `cost_delta_above_threshold` (M5-T05). |
| **Exclusion** | A fixture not compared because a run is missing/invalid; always explicit with a reason, never counted as a zero-cost success; returned by `GET /diffs/{id}` as `{fixture_id, side, reason}` (M5-T06). |
| **Uncontrolled diff** | Diff whose provenance shows differing base/candidate concurrency (`concurrency_base` != `concurrency_candidate`); latency regression flags are suppressed and explained as `latency_uncontrolled` (M5-T05). |
| **Console** | M5 read-only React + TypeScript + Vite static client in `console/` (Vite 7/React 19/TS 5.9/ESLint 9/Vitest 5/Playwright 1.66) talking only to the public REST API. Runtime `/config.js` supplies `window.__CONSOLE_CONFIG__` (`apiBaseUrl`, optional `apiToken`) so no token is baked into the bundle; typed `ApiClient` maps `ApiError` envelopes and supports runs, events, tool calls, versions, fixtures, diffs/items and `createDiff`; layout shell routes `/runs`, `/runs/:runId`, `/diffs`, `/diffs/:diffId` (M5-T07). `/runs` lists runs with URL-synced status/agent/trigger/offset filters, limit 20, Previous/Next pagination, text+glyph status badges and distinct loading/empty/error states; Playwright e2e runs against a deterministic mock-API/static harness (M5-T08). |
| **Run list filters** | Console `/runs` URL parameters `status`, `agent`, `trigger`, `offset`, mapped to `GET /runs?status=&agent_name=&trigger_type=&limit=&offset=`; `trigger_type` is validated by the API (`api\|chat\|cron\|webhook\|diff`, unknown -> 422) and Apply resets `offset` to 0 (M5-T08). |
| **Clean start** | M6 test: fresh checkout + fresh environment + documented commands to healthy + one smoke run, timed (<= 10 min target). |
| **SLO** | Service level objective draft in `docs/SLO.md`, filled with measured values from reports in M6; aspirational numbers are labelled. |
| **Rollback drill** | M6 exercised procedure: previous image tag, readiness check, history unchanged, recorded with timestamps. |
| **Claim** | A number/statement for README, docs or release notes; tracked in `CLAIMS_REGISTER.md`; `unmeasured` until a committed report exists. |
| **Spec vs reality** | Mandatory section in every design/ADR recording where implementation/measurement differed from the design and what changed. |
| **Don't say** | Phrases forbidden without qualification: `production-ready`, `exactly-once`, `highly available`, unqualified `secure sandbox`. See CLAIMS_REGISTER anti-claims. |
