# Architecture

The platform separates the **control plane** (durable run state and lifecycle) from the
**execution boundary** (sandboxes and workspace state). PostgreSQL is authoritative; Redis/RQ
carries run identifiers only; the worker is the single writer of terminal transitions.

## Component map

```mermaid
flowchart TB
  subgraph Control["Control plane (M1-M3, implemented)"]
    API[FastAPI app<br/>runs · schedules · webhooks · events/SSE · metrics · health · MCP registry]
    SVC[RunService + ScheduleService + McpRegistry]
    REPO[SqlRepository / InMemoryRepository]
    Q[RQQueue adapter]
    API --> SVC --> REPO
    API --> Q
  end

  subgraph Data["State (M1-M3, implemented)"]
    PG[(PostgreSQL 16<br/>runs · run_events · schedules · M4 registry/policy tables)]
    Redis[(Redis 7 / RQ<br/>run ids only)]
  end
  REPO --> PG
  Q --> Redis

  subgraph Exec["Execution (M2-M3, implemented)"]
    W[Worker<br/>claim · heartbeat · retry · deadline]
    WK[SandboxTaskRunner<br/>facts -> lifecycle errors]
    SB[DockerSandboxRunner<br/>one container per attempt]
    OUT[OutputStore<br/>bounded stdout/stderr refs]
    WS[Workspace store<br/>manifest v1 · CAS blobs · verified restore]
    W --> WK --> SB
    SB --> OUT
    SB -.-> WS
  end
  Redis --> W
  W --> SVC

  subgraph Recover["Triggers + recovery + observability (M3, implemented)"]
    TR[Triggers: API · cron · webhook · chat]
    REAP[Lease reaper<br/>token fencing · backoff · fail/cancel]
    RECON[Redis restart reconciler<br/>5 s tick · 30 s queued age]
    OBS[OpenTelemetry · Prometheus · JSON logs · SSE]
  end
  TR --> API
  REAP --> REPO
  RECON --> REPO
  SVC -.-> OBS

  subgraph Later["M4-M5 implemented, M6 designed"]
    GW[MCP tool gateway · policy · approvals/resume · model gateway/budgets<br/>M4-T01..T17 registry, adapters, gateway, policy, approvals/resume, budgets + model gateway/API + RAG workload tools + sanitised history/audit + adversarial matrix/rate limit + real prompt-injection scenario + model cost report implemented; M4 gate 7/7]
    UI[React read-only console · version diff<br/>M5 complete - gate 8/8: registry/version API + fixture sets + diff worker/API + paired comparison + detail/items + console (runs list/detail, diff views, accessibility pass) + real two-version RAG diff (44 regressions) + static nginx compose service in smoke; reports version_diff.md + console_e2e.md]
  end
  W -.-> GW
  UI -.-> API
```

## Run lifecycle

```text
queued --claim--> running --exit 0-------------> succeeded
  |                  | transient + attempts left -> queued (backoff, run.retry_scheduled)
  |                  | permanent / exhausted -----> failed
  |                  | wall-clock timeout ---------> timed_out
  |                  | OOM kill -------------------> failed (sandbox_oom)
  | cancel queued --> cancelled
  | cancel running -> running(cancel_requested) -> cancelled
running --stale recovery primitive--> queued | failed   (M3: attempt-token fencing + lease expiry reaper)
M4 (T08/T10): running -> blocked (approval, lease released) -> running (same-attempt resume) / cancelled
```

`blocked` is a public status: M4-T08 adds `running -> blocked` (approval gate, lease released,
`attempt_token` kept); M4-T09 decides approvals (`pending -> approved|denied`, expiry/stale
persisted); M4-T10 resumes an approved run directly `blocked -> running` with the same
`attempt_token` and persisted step cursor (`run.resumed`) so the normal queued claim cannot mint
a new attempt; `blocked -> cancelled` stays reserved. Terminal runs are immutable. Illegal
transitions raise `InvalidTransition`; they never return success.

## Data and invariants

- **`runs`**: identity, agent name/version, trigger type, input, canonical SHA-256
  `request_hash`, `idempotency_key`, status, attempt counts, timeout, `available_at`,
  `deadline_at`, `heartbeat_at`, `row_version`, output, bounded error code/message, timestamps.
  Unique `(agent_name, idempotency_key)`.
- **`run_events`**: append-only history with unique `(run_id, seq)`; ordered pagination by
  `seq`. Events are emitted for transitions and retries, not for heartbeat ticks.
- **Guarded updates**: every write is `UPDATE ... WHERE id=? AND row_version=? AND status=?`
  (plus optional conditions such as `cancel_requested=false`). Zero rows means a stale writer.
- **Idempotent create**: first request commits the run and `run.created` + `run.queued` events in
  one transaction, then dispatches; an identical replay compares the canonical fingerprint and
  returns 200 without re-enqueueing; a different body with the same key returns 409. If dispatch
  fails after commit, the API returns 503 `queue_unavailable` and the durable `queued` row remains.
- **Retry policy**: transient failures requeue with `min(base * 2**(attempt-1), cap)` while
  `attempt < max_attempts`; exhaustion fails once with `runner_exhausted`. Timeout is terminal.
- **Cancellation**: queued runs transition directly to `cancelled`; running runs set a flag
  guarded without bumping `row_version`, and the worker calls `finish_cancelled` cooperatively.

## Sandbox boundary (M2)

- One container per attempt, started by the worker process; no container ever sees
  `/var/run/docker.sock`, bind mounts, devices or published ports.
- Isolation controls (asserted from `docker inspect`): uid/gid `10001:10001`, `--cap-drop ALL`,
  `no-new-privileges`, read-only rootfs, `network none`, pids/memory/memory-swap/CPU limits,
  wall-clock timeout; `/work` is a per-attempt bind mount of a dedicated host workspace dir under
  `STORE_DIR/tmp/ws-*` (the only host path exposed, cleaned after snapshot). See
  [`adr/003-sandbox-isolation.md`](adr/003-sandbox-isolation.md) and
  [`reports/sandbox_security.md`](../reports/sandbox_security.md).
- The runner returns facts (`exit_code`, `timed_out`, `oom_killed`, `duration_ms`, output refs and
  truncation flags, `error`). `SandboxTaskRunner` maps facts to typed errors and the worker writes
  the single terminal state.
- Output: reader threads drain both pipes, storing at most `output_bytes` under
  `STORE_DIR/outputs/<run_id>/<attempt>/{stdout,stderr}.txt` via temp file + `os.replace`.
- Timeout: `SIGTERM`, poll container state up to `grace_seconds` (default 5 s), then `SIGKILL`.
- Workspace manifest v1: deterministic canonical JSON, sorted relative entries
  (`file`/`dir`/`symlink`), sha256/size/mode, stats with dedup ratio, path-normalisation and
  symlink-containment validation.
- Workspace store: content-addressed blobs at `blobs/sha256/<first2>/<full64>` written via temp
  file + `os.replace`; snapshots store blobs + manifest under `manifests/<run_id>/<attempt>.json`;
  restore pre-validates the manifest and every blob, writes to a staging directory, verifies each
  restored file's size and SHA-256, and swaps into place only on success. Corrupt or missing
  blobs fail closed with the blob hash named and no partial destination. Profile-driven path/
  directory caching plus the full 20k/50k × dupes 0/30/70% benchmark are complete; `tar` remains
  the fastest baseline and incremental warm snapshot is 31–35% faster than copy but slower than
  `tar`, so no speedup is claimed (see `reports/snapshot_benchmark.md`).

## Triggers, recovery and observability (M3, complete)

- Triggers: API, cron (`schedules` + advisory-lock scheduler, DST-aware slots, deterministic
  `trigger_key`), signed webhook (`POST /webhooks/{source}`), chat (`POST /runs?trigger_type=chat`).
- Event history is durable in `run_events`; `GET /runs/{id}/events?after_seq=&limit=` provides
  cursor pagination and `GET /runs/{id}/events/stream` is DB-backed SSE with `Last-Event-ID` replay.
- Attempt tokens + 5 s heartbeat / 30 s lease TTL fence worker writes; the reaper recovers
  expired leases (backoff/fail/cancel), the reconciler re-enqueues lost queued jobs after a
  Redis restart, and `RetryScheduler` fails over delayed retry dispatch.
- Telemetry: OTel trace chain (`run.create` → `queue.enqueue` → `worker.claim` →
  `sandbox.execute` → `worker.complete`), bounded Prometheus metrics at `/metrics`, and
  redacted JSON logs. Evidence: `reports/load_test.md`, `reports/chaos.md`,
  `reports/event_query.md`, `reports/m3-observability.md`.

## MCP tool governance (M4, complete - M4-T01..T17; gate 7/7)

- Locked contracts in `policy/enums.py`: policy effect/reason codes, 10-stage evaluation
  order, approval states/transitions, tool-call statuses and `run_budgets` fields.
- Migration `0005_m4_registry` adds `mcp_servers`, `tool_definitions` (unique server/name/version,
  schema hash, risk class) and `policy_rules` (effect check, priority/enabled lookup index);
  migration `0006_m4_tool_calls` adds `tool_calls` (unique run/attempt/step) and `audit_events`.
- `mcp/registry.py` + `api/mcp.py`: server register/list, discovery with captured input/output
  JSON schemas and canonical `schema_hash` (idempotent repeat, 409 conflict, 422 malformed,
  502 unavailable), health ping and `GET /tools?server=&name=`.
- `mcp/adapters/`: `ToolAdapter` protocol, deterministic `FakeToolAdapter`, and real
  `StdioMcpAdapter` on pinned `mcp==2.4.0` (short-lived stdio session, `env_refs` names only).
- `mcp/gateway.py` + `api/tool_calls.py`: `POST /tool-calls` resolves tool/version, validates
  arguments against schema + 16 KiB cap, checks running-run/attempt-token ownership plus
  `(run_id, attempt_token, step)` replay uniqueness, evaluates policy through `PolicyService`
  (higher priority first; at equal priority deny > require_approval > allow; higher
  `rule_version` then id; default deny), invokes through the adapter, returns an envelope and
  persists `tool_calls`/`audit_events` with `policy_rule_id`/`rule_version`.
- `policy/conditions.py`, `policy/engine.py`, `policy/service.py` + `api/policies.py`: validated
  condition subset (`risk_class`, `arg_keys`, `arg_equals`, `arg_max_length`; ANDed literal
  JSON), versioned admin `POST /policies` and `PATCH /policies/{id}` (new version row + old row
  disabled in one transaction; identical patch no-op), and fail-closed `policy_unavailable`
  denials when rule lookup or evaluation fails.
- `approvals` + `policy/approvals.py` (Pydantic-free dataclass) + migration `0007_m4_approvals`:
  one pending approval per `require_approval` tool call bound to `(run_id, attempt_token,
  tool_call_id)` with `expires_at` (default 24 h), status `pending/approved/denied/expired/stale`
  and one-time `used_at`/`used_by_tool_call_id` guard columns; `tool_calls.approval_id` links the
  call. Gateway returns 202 `awaiting_approval`, inserts the tool call, creates the approval,
  moves the run `running -> blocked` through `RunService.suspend_for_approval` (guarded on
  running/row_version/attempt_token), clears `lease_owner`/`lease_expires_at`, keeps
  `attempt_token`, emits `approval.requested`, and never invokes the provider. A lost suspension
  guard race marks the approval `stale` and denies the call `run_not_running` (409); blocked
  runs reject duplicate/new calls (409) and the reaper ignores them (worker slot released).
- `policy/approvals.py` `ApprovalService` + `api/approvals.py`: `GET /approvals?status=` lists
  approvals with run/tool/arguments-summary/reason/expiry after lazily marking overdue or
  attempt-changed pending rows `expired`/`stale`; `POST /approvals/{id}/decide` records
  one-time approve/deny (guarded `pending -> approved|denied`, idempotent identical repeats,
  409 `decision_conflict`/`approval_expired`/`approval_stale`, audit `approval.decide`);
  `consume` atomically marks `used_at`/`used_by_tool_call_id` once for the bound
  tool_call/attempt and rejects replay/wrong-call/expired/stale/not-approved.
- Resume path (M4-T10): migration `0008_m4_resume` adds `runs.state` JSONB. `require_approval`
  persists `step_cursor`/`pending_tool_call_id`/`approval_id`; approve enqueues
  `process_resume_job(run_id, approval_id)`; `RunService.claim_resume` guards
  `blocked -> running` on the same `attempt_token`/attempt (new lease, `run.resumed` event);
  `ToolCallingRunner` re-enters the tool script at the saved step, and the gateway resumes the
  existing `awaiting_approval` call only with identical tool/version/args_hash, consumes the
  approval once, executes the call once, audits `approval_id` and advances the cursor.
  Changed args are `replay_rejected`; expired/stale/replayed approvals fail closed (call
  `denied_by_policy`, run failed with that code); duplicate resume jobs skip.
- Budgets & pricing (M4-T11): migration `0009_m4_budgets` adds `run_budgets` and `model_calls` +
  ORM rows; `model/pricing.py` provides versioned USD-per-1k pricing (`MODEL_PRICING_JSON`,
  `local-free-v1` default, 6dp quantized cost); `model/budgets.py` `BudgetService` provides
  `ensure_budget` (Settings limits 8000/4000/0), `check_before_call` pre-check (tokens in/out +
  estimated cost → `budget_exceeded` detail), and `record_usage` atomic post-accounting (exact
  known usage/cost + `pricing_version`, `overruns` +1 per overrunning call, unknown tokens →
  `tokens_unknown=true`, `cost_usd=NULL`, no budget delta).
- Model gateway wrapper & budget API (M4-T12): `model/providers.py` deterministic fake and
  OpenAI-compatible HTTP `/chat/completions` provider (`MODEL_PROVIDER_URL`,
  `MODEL_PROVIDER_API_KEY` env-only, default fake); `model/gateway.py` `ModelGateway.generate`
  estimates input tokens + requested output, pre-checks tokens/cost, records refusal/outcome
  rows, withholds text on post-call overrun, returns unknown-usage text with NULL cost and
  maps provider failures to safe `provider_error`; `GET /runs/{id}/budget` returns limits,
  usage, remaining/flags and USD 6dp strings.
- `mcp/envelope.py`: redacts secrets/PII recursively before serialization, enforces 256 KiB raw
  and 32 KiB model caps (`truncated=true` safe preview), validates the envelope, and ensures only
  a compact summary (never raw data) is persisted; injection text remains untrusted data.
- RAG workload tools (M4-T13): `mcp/adapters/sql_guard.py` adapts the `mcp-sql-agent` read-only
  guard (single SELECT/WITH, forbidden write/DDL keywords outside literals, explicit table
  allowlist, mandatory clamped integer LIMIT) and opens SQLite `mode=ro` + `query_only=ON`
  with an authorizer limiting SELECT/READ to allowlisted tables/functions/recursive CTEs.
  `mcp/adapters/rag.py` `RagToolAdapter` discovers and serves `search_policy` (query 1-512,
  `k` 1..10, doc_id/title filters, 5 s deadline, deterministic results + citations) and
  `query_sql` (sql 1-2048, 200-row clamp, 3 s progress-handler statement deadline, typed
  `query_rejected`/`query_failed`/`timeout`, results as data). `mcp/gateway.py` adds optional
  `default_timeout_seconds` (10 s in app/worker) and `tool_timeouts` (5 s/3 s) with bounded
  future invocation mapping timeout to failed/timeout + audit error. Both tools are
  registered, discovered, policy-ruled and audited through the same gateway path.
- History and sanitised audit query (M4-T14): `api/audit.py` adds `GET /runs/{run_id}/tool-calls`
  (`{run_id, items, count}` ordered by step/id; status, policy rule id/version/effect, latency,
  args hash/summary, compact result summary, audit/approval ids; no raw output or arguments)
  and `GET /audit?run_id=` (optional run filter, sorted `(ts, id)`; actor/run/attempt/action/
  tool/version/decision/reason_code/approval_id/latency/meta). Both validate run ids (404
  `run_not_found`) and sanitise again at read time (`redact_text` + `sanitize_fields`,
  sensitive keys/Bearer/key=value/e-mail redacted). `scripts/audit_sample.py` produces the
  committed supporting sample `reports/m4-audit_sample.md`; audit listing is unpaginated in M4.
- Adversarial matrix + rate limit (M4-T15): `tests/adversarial/test_policy_matrix.py` maps
  every §5.7 row to a named test (17 non-integration rows incl. fail-closed, injection,
  secret redaction, model overrun, approvals, rate limit) and
  `tests/adversarial/test_decide_concurrency_postgres.py` proves one winner / one 409
  `decision_conflict` under PostgreSQL concurrency. `ToolGateway` enforces a per-`(run,
  tool)` admitted-call budget default 20 (`TOOL_MAX_CALLS_PER_RUN`): over-limit calls are
  denied `rate_limited` (tool_call `budget_exceeded`, audit rule/version, no provider call or
  queue); count is best-effort per process (documented limitation).
  `reports/policy_adversarial.md` records 18/18 expected vs actual, policy latency p50
  0.0162 ms / p95 0.0200 ms, fail-closed and audit completeness.
- Real prompt-injection scenario (M4-T16): `tests/adversarial/test_prompt_injection_workload.py`
  runs `RagToolAdapter.search_policy` over a SQLite-backed corpus containing an instruction to
  `DROP TABLE orders`; the text is returned unchanged as untrusted `data`, policy rules and
  approvals/events/queue stay unchanged, follow-on `query_sql` is denied `tool_not_allowed`
  before adapter invocation, adapter calls stay only `search_policy`, SQLite data is
  untouched and audit records allow then deny.
- M4-T17 close: ADR 006 accepted; design 004 open questions resolved and Spec vs reality filled;
  `reports/model_cost.md` complete with 8 deterministic `FakeModelProvider` scenarios (inside
  budget exact cost; pre-check refusals `tokens_in_limit`/`tokens_out_limit`/`cost_limit_usd`
  with provider calls 0; post overruns full usage/cost + text withheld + `overruns=1`;
  missing/partial usage `tokens_unknown=true` + cost NULL + budget unchanged; pricing v1;
  no paid API call, HTTP provider contract via MockTransport); reports index 10/15; M4 gate
  7/7 passed.

## Version diff and console (M5 complete - M5-T01..T13)

- Migration `0010_m5_registry` adds `agents` (unique name), `agent_versions` (unique
  `(agent_id, version)`, JSONB tools/settings, config_hash index), `fixture_sets`, `fixtures`
  (unique `(set_id, name)`), `diff_jobs` (status check `queued|running|succeeded|failed`,
  JSONB settings/summary/provenance), `diff_items` (unique `(diff_id, fixture_id)`, outcomes/
  latency/cost/tokens, flags/explanations/exclusions) and nullable `runs.agent_version_id` FK
  (`ON DELETE SET NULL`).
- PostgreSQL trigger `trg_agent_versions_immutable` (`prevent_agent_version_mutation`) rejects
  UPDATE/DELETE on `agent_versions` so version configs are immutable; downgrade drops only M5
  objects/column and preserves M1-M4 run history.
- M5-T02 adds the immutable version registry API (`api/versions.py`, `versions/`):
  `POST /agents/{name}/versions`, `GET /agents/{name}/versions`, `GET /agent-versions/{id}`.
  `config_hash = sha256(canonical_json({version, model, prompt_ref, tools, settings}))`;
  tools stored sorted by `(name, version)`, settings canonical JSON <=16 KiB, max 64 tools.
  `prompt_ref` is content-addressed `sha256:<64 lowercase hex>` over prompt text (text is not
  stored); tool refs must match M4 `tool_definitions`; duplicate `(agent, version)` 409
  `version_exists`; unknown agent/version 404; no mutation routes.
- M5-T03 adds fixture sets (`fixtures/`, `api/fixtures.py`): `POST /fixture-sets` accepts
  explicit `{name, source?, items: [{name, payload}]}` or `{name, generator:
  "rag_golden_set", subset}`; `GET /fixture-sets` lists metadata; `GET /fixture-sets/{id}`
  returns metadata plus paginated items ordered by fixture name. The golden loader reads a
  vendored snapshot of `projects/02-rag-agent/eval/golden.jsonl` (golden v2, 150 questions,
  `src/agent_platform/fixtures/data/rag_banking_golden_v2.jsonl`), names rows `q-001`... by
  source line and supports `all|smoke|dev|held-out|answerable|unanswerable` subsets;
  `fixture_set_hash` is SHA-256 over canonical items sorted by name (set name/source/ids/
  timestamps/input order excluded), so the hash changes iff items change. `scripts/seed_fixtures.py`
  seeds the golden set idempotently by hash.
- M5-T04 adds `diff/` (`contracts`, `errors`, `service`, `worker`) + `api/diffs.py` and a
  dedicated compose `diff-worker` (`python -m agent_platform.diff.worker`, queue `diffs`,
  `DIFF_WORKER_ENABLED`): `POST /diffs` 202, `GET /diffs?status=`, `GET /diffs/{id}`. The
  worker claims queued->running atomically, creates a base + candidate run per fixture with
  `trigger_type=diff`, `runs.agent_version_id` linked to immutable versions, deterministic
  idempotency keys and identical timeout/max_attempts, dispatches with bounded concurrency
  alternating base/candidate order, waits for terminal or wait bound, cancels stragglers
  as explicit `base_timeout`/`candidate_timeout` exclusions, persists `diff_items` run links
  plus job summary/provenance, and marks failed `base_run_failures`/`candidate_run_failures`/
  missing reference/`queue_unavailable` (partial failures remain comparable; duplicate
  delivery skipped).
- M5-T05 adds paired comparison (`diff/compare.py`) wired into `DiffWorker` before
  `diff_items` persistence: outcomes normalize to six classes (`unknown` becomes an explicit
  `invalid_outcome` exclusion), latency comes from run start/finish, tokens/cost from
  `model_calls` (unknown stays null), flags/explanation codes cover `outcome_changed`,
  `new_failure`, `fixed_failure`, `latency_regression` (inclusive
  `delta >= max(50 ms, 20% of base)` on completed pairs), `cost_delta` and unknown/
  uncontrolled latency cases; uncontrolled concurrency suppresses latency regression flags;
  summary reports paired counts, deltas, unknown counts and answered counts per side with
  unknown-affected sums null; provenance records both concurrency sides, `uncontrolled` and
  the latency threshold.
- M5-T06 exposes diff detail (`api/diffs.py`, `diff/service.py`): `GET /diffs/{id}` returns
  `exclusions`, `regressions` and separate `fixed_failures` derived from persisted items
  (empty lists for pending/failed jobs without items); `GET /diffs/{id}/items?limit=&offset=&flag=`
  paginates ordered per-case rows with validated flag filtering (default 20, max 100) and
  filtered count; `GET /diffs/{id}/items/{fixture}` accepts fixture id or name; per-item
  rows expose run links, outcomes, nullable latency/cost/tokens, flags, explanation codes
  and exclusions.
- M5-T07 scaffolds `console/` (Vite 7 + React 19 + TypeScript 5.9): static bundle reads
  runtime `/config.js` (`window.__CONSOLE_CONFIG__`: normalized `apiBaseUrl`, optional
  `apiToken`, config-error screen when missing; no token baked into build), typed
  `ApiClient` with bearer/query/POST/abort/`ApiError` mapping, and a layout shell with
  accessible skip link/nav/main/footer routes `/runs`, `/runs/:runId`, `/diffs`,
  `/diffs/:diffId` plus `/` -> `/runs` and not-found; page bodies are placeholders.
- M5-T08 adds the `/runs` list view: `GET /runs` validated `trigger_type` filter (422 on
  unknown) in SQL/memory/service; URL-synced filters (`status`, `agent`, `trigger`,
  `offset`), limit 20 + offset, labelled form (Apply resets offset, Reset clears),
  Previous/Next pagination with `Showing X–Y of Z runs`/`Page N of M`, `StatusBadge` with
  label+glyph+tone (never colour-only), distinct loading/empty/error states with API
  code/message + Retry, aborted stale requests never shown as current, hostile names
  rendered as text. Story-like fixtures in `src/fixtures/runs.ts`, 16 new Vitest tests
  (25 total), Playwright 1.66 Chromium e2e (5 tests) against deterministic
  `e2e/server.mjs` serving `dist/`, runtime `/config.js` and a seeded mock `/api/runs`;
  CI `lint-test` installs Chromium and runs `npm run e2e`.
- M5-T09 adds `/runs/:runId` detail: independent fetches for run, cursor-paginated event
  history (`limit=100`, `after_seq` until `count`, deduped/sorted strictly by `seq`) and
  sanitised tool calls; summary/failure class/trace/UTC timestamps; ordered event timeline;
  compact tool-call table without raw `result_summary`/`args_summary`/run `output`;
  loading/empty/error+Retry per section so partial failures keep summary + tool calls;
  `Back to runs` and keyboard operability; 33 Vitest + 9 Playwright tests.
- M5-T10 adds diff views: `/diffs` lists agent versions, fixture sets and recent diffs and
  creates a diff (client validation, `POST /diffs`, navigate to detail); `/diffs/:diffId`
  polls pending jobs, shows failed error codes, provenance, summary (null as `—`),
  regressions/fixed failures/exclusions, flag-filtered paginated items and a per-case
  explanation fetched from the single-item endpoint; 45 Vitest + 12 Playwright tests.
- M5-T11 completes the accessibility pass: axe WCAG 2 A/AA + 2.1 A/AA scans (0 violations)
  over all views, error/partial/failed states and dark scheme; keyboard focus-order and
  operability tests; status badges label+glyph; manual checklist
  `console/A11Y_CHECKLIST.md`; 10 accessibility tests, 22 Playwright total.
- M5-T12 adds the real two-version comparison pipeline. `workloads/rag.py`
  (`RagWorkloadRunner`, `RUNNER=rag`) is a thin adapter over the sibling
  `rag-banking-assistant` project: it resolves the immutable version via
  `runs.agent_version_id`, validates strict workload settings (`workload`, `chunking`,
  `retrieval_k`, `min_overlap`), calls the real `ExtractiveAnswerer` and emits bounded
  `answered`/`refused` outcomes (`rag_*` error codes on bad version/config/input/evaluator).
  `RagProjectEvaluator` lazily imports the RAG project (`RAG_PROJECT_PATH`, optional `rag`
  extra) and caches built indexes per `(chunking, model)`, reused across per-run jobs in a
  `SimpleWorker` (`RQ_SIMPLE_WORKER=true` on POSIX; automatic on Windows). Diff jobs use a
  7300 s RQ timeout so wait bounds up to 7200 s are honoured. `scripts/run_real_version_diff.py`
  pre-registers baseline `min_overlap=0.3` vs candidate `0.95` and runs the full 150-question
  golden set: 150/150 compared, 0 excluded, 44 `outcome_changed` (answered 120 -> 76), 30
  unanswerable refused both sides, 0 new/fixed failures, 1 `latency_regression` (single
  sample), cost/tokens null with 150 unknown; 33 new tests = 616 non-integration + 86
  integration.
- M5-T13 adds the static console service to compose: `console/Dockerfile` (Node 22 build stage
  running `npm run build` incl. `scripts/check-bundle.mjs` secret/HTML scan, then
  `nginxinc/nginx-unprivileged:1.27-alpine` as uid/gid 101 on port 8080), `console/nginx.conf`
  (SPA fallback to `index.html`, `/config.js` `no-store`, immutable hashed `/assets/`,
  same-origin `/api/` proxy to `api:8000`, security headers, `/healthz`), and
  `console/docker-entrypoint.d/40-console-config.sh` generating runtime `/config.js` from
  `CONSOLE_API_BASE_URL` (default `/api`) and `CONSOLE_API_TOKEN` (default empty, escaped; no
  token baked into the image). Compose adds the `console` service on `8088:8080` depending on
  API health. `scripts/smoke.py` `check_console` verifies healthz, HTML shell, runtime config,
  built asset, API proxy and forbidden secret/URL patterns; CI `compose-smoke` waits on both
  API readiness and console healthz and passes `CONSOLE_BASE_URL`. Local compose smoke passed
  (`console smoke: ok`). `reports/version_diff.md` and `reports/console_e2e.md` are complete,
  ADR 008/009 accepted, design 005 Spec vs reality filled; 3 new smoke unit tests = 619
  non-integration + 86 integration, 45 Vitest + 22 Playwright unchanged. M5 gate 8/8 passed.

## Production delivery (M6 complete - `v0.1.0` released, not production-ready)

- M6-T01 finalizes compose: `migrate` one-shot job (`alembic upgrade head`) gates
  `api`/`worker`/`diff-worker`; healthchecks cover postgres (`pg_isready`), redis
  (`redis-cli ping`), api (`/health/ready`), console (`127.0.0.1:8080/healthz`), and
  `worker`/`diff-worker` via `python -m agent_platform.worker.healthcheck`
  (`HEALTHCHECK_QUEUE=runs|diffs`, reads RQ `rq:worker:*` registrations in Redis, fails
  closed on Redis errors). Named volumes `pgdata`, `redisdata` (`--appendonly yes`),
  `workspace` (`worker` `/data/workspace`, `STORE_DIR`), `prometheusdata`; long-running
  services use `restart: unless-stopped`. An opt-in `prometheus` profile
  (`docker compose --profile prometheus up -d prometheus`) scrapes `api:8000/metrics`;
  Prometheus target verified `health=up`. Clean startup on this Windows/Docker Desktop host:
  no-cache rebuild 25.7 s + start 18.7 s to all six services healthy + smoke 0.8 s =
  45.3 s (<=10 min, base images warm; cached 23.1 s + 0.8 s); recorded in
  `reports/clean_start.md`. Compose smoke still uses the inert `EchoRunner` (sandbox
  runner in compose not claimed). M6-T02..T13 then completed image audit, K8s kind apply,
  CI gates G1-G7, SLO fill, runbook exercise, rollback drill, threat/design review, README +
  narrated demo, final verification/cleanup and the `v0.1.0` release (15/15 gate reports
  complete; release workflow run `51583902850` success with verified tar.gz checksums).

## Trust zones and boundaries

| Zone | Trust | Control |
|---|---|---|
| Client → API | untrusted input | Pydantic schema, domain bounds, error envelope |
| API ↔ PostgreSQL | trusted | guarded updates, constraints, migrations |
| API ↔ Redis/RQ | trusted transport | run ids only; no authoritative state |
| Worker → Docker daemon | privileged boundary | worker is the only daemon client; agent containers never mount the socket |
| Agent container → workspace | untrusted | non-root, read-only rootfs, per-attempt bind-mounted workspace, no network, limits |
| MCP tools (M4) | untrusted output | gateway-only invocation, schema validation, policy, audit |

Full threat model: [`THREAT_MODEL.md`](THREAT_MODEL.md).

## Supplementary visual diagram

The Mermaid diagrams in this document and the README remain the living, diffable source. A
supplementary editorial architecture overview is kept as Diagram Design HTML + SVG:
[`docs/diagrams/architecture-overview.html`](diagrams/architecture-overview.html) (source) and
[`docs/diagrams/architecture-overview.svg`](diagrams/architecture-overview.svg) (export).
Generation notes, checks and regeneration commands: [`docs/diagrams/README.md`](diagrams/README.md).
