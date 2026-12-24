# 005 - Version Diff Engine and Read-Only Web Console

| Field | Value |
|---|---|
| Author | Nguyen Hong Nhat Long |
| Date | 2026-12-17 |
| Status | complete - M5-T01..T13 implemented (migration `0010_m5_registry`, immutable version registry API, fixture-set loader/API, async diff job worker/API, paired comparison/unknown rules, diff detail exclusions/regressions + paginated items API, console scaffold with typed client/routes/runtime config, runs list view + Playwright e2e list, run detail view with ordered timeline/compact tool calls + e2e, diff create/detail views + e2e diff flow, accessibility pass with axe WCAG A/AA + keyboard e2e + manual checklist, thin `rag-banking-assistant` workload runner + preregistered real two-version diff, static console service in compose + smoke, reports complete; 13/13 tasks) |
| Milestone | [M5](../milestones/M5-version-diff-console.md) |
| Related ADRs | [008-diff-semantics](../adr/008-diff-semantics.md), [009-console-stack](../adr/009-console-stack.md) |
| Measured results | real two-version diff complete (M5-T12/T13): diff `3628da47-d6bb-4ca6-92b9-d94a505e2916`, 150/150 compared, 0 excluded, 44 `outcome_changed` (answered 120 -> 76), 0 new/fixed failure, 1 `latency_regression` (single sample), cost/tokens null with 150 unknown; console complete (M5-T11/T13): 45 Vitest, 22 Playwright e2e (10 axe/keyboard), 0 axe violations, bundle scan 0 findings, console in compose smoke; reports `version_diff.md`, `console_e2e.md` complete |

## 1. Problem and why now

M4 gives the platform real, governed agent runs. The next question a team asks before changing a
prompt, a model or a tool list is: **did version B of the agent get better, worse, or just
different?** A platform that can only show "latest run succeeded" cannot answer that. M5
delivers two related capabilities: a tool that lines up runs of two agent versions, compares
outcomes, duration and cost-related signals and highlights regressions through an API with a
simple view in the web console, plus a run-status view with an activity log. A small
React/TypeScript console is included because M5 is the first point where there is enough real
data to show in a browser.

Two normal failure modes this design explicitly rejects:

- subtracting two global averages and calling every difference an improvement;
- treating unknown cost or missing runs as zero.

## 2. Goals / non-goals

- Goal: an immutable agent-version registry with a config hash: model, prompt reference/version,
  tool list with versions, runtime settings. Editing a version is creating a new version.
- Goal: a fixture-set concept: named, versioned inputs derived from the RAG project's 130-question
  golden set and small deterministic fixtures for tests.
- Goal: a diff job that runs (or accepts existing runs of) base and candidate versions on the
  exact same fixture set under controlled conditions and persists per-case and aggregate results.
- Goal: regression classification with explanation codes: outcome changed, new failure, fixed
  failure, latency regression, cost/token delta, missing data, unknown values.
- Goal: a read-only React + TypeScript console with run list/status, run detail with event
  timeline, and diff view; Playwright e2e in CI; every list state (loading, empty, error, partial)
  handled.
- Goal: measured evidence with two real versions of `rag-banking-assistant`: at least one found
  regression or an honest negative result, reported.
- Non-goal: a notebook replacement, chart builder, leaderboard across unrelated workloads,
  editing/admin UI, causal claims from uncontrolled comparison, or claiming LLM-judge outcomes are
  independently human validated.
- Non-goal: fixing the RAG project's own quality numbers; M5 compares them, it does not improve
  them.

## 3. Constraints (hard numbers)

| Constraint | Value | Source |
|---|---|---|
| Golden fixture set | `rag-banking-assistant` 130-question set (or a documented subset with held-out discipline) | 02-rag-agent reports |
| Fixture-set version | content hash recorded in every diff | this design |
| Diff API | async job with explicit `queued | running | succeeded | failed` states | this design |
| Regression thresholds | outcome change is always flagged; latency regression if `delta_ms >= max(50 ms, 20% of base)`; cost delta always reported | ADR 008 |
| Console runtime | static build served by nginx in compose; talks only to public API | console stack ADR 009 |
| Browser tests | Playwright chromium; headless in CI; no access to DB/queue/secrets | this design |
| Time box | 1 milestone; e2e and contrast/a11y checks part of the gate, not a follow-up | ../../CONTRIBUTING.md |

## 4. Options considered

| Option | How it works | Why rejected / chosen | Evidence |
|---|---|---|---|
| Compare only global averages of two version runs | mean latency, mean cost | hides per-case flips; a version that fails 10 hard questions can look cheaper | rejected; paired fixture design |
| Fresh runs of both versions on the same fixture set at diff time (chosen) | diff job creates two run sets under one controlled config and compares paired results | removes confounders (different inputs, different worker count); reproducible provenance | ADR 008 |
| Accept arbitrary existing runs | user picks any base/candidate runs | cheap, but confounded by config/runtime drift; can hide regressions | rejected as default; a documented "compare these two runs" view can be a later read-only feature |
| LLM-judge score as the only outcome | judge decides better/worse | non-deterministic, self-graded, prompt injectable; not a platform metric | rejected; platform uses typed outcomes and workload-provided metrics; judge scores are recorded as one extra metric with calibration note |
| Statistical significance claim from small N | p-values on 20 cases | overstated precision; paired categorical counts are what is honest at this N | rejected; report counts + raw deltas; CI only with justified method (ADR 008) |
| React + TypeScript + Vite SPA (chosen) | static build, typed API client, Playwright e2e | small enough; no server-rendering dependency; typed client surface | ADR 009 |
| Server-rendered Jinja templates | no JS build chain | no typed SPA client or component tests | rejected |
| Next.js / SSR framework | richer routing/SEO | overkill for an internal read-only console; adds a server runtime to deploy | rejected in ADR 009 |

## 5. Design

### 5.1 Components

```
REST API (FastAPI)              Diff worker (RQ job)
  /agents, /agent-versions  ──►  load fixture set (hash)
  /fixture-sets                   create base run set (agent_version=base, fixture_set)
  /diffs (POST) ─────────────►    create candidate run set (agent_version=candidate)
  /diffs/{id} (GET)               wait for both terminal (bounded; timeouts recorded as exclusions)
  /diffs/{id}/items               join per fixture → normalize outcomes → compare paired
                                  persist diff_items + summary + exclusions
                                  events: diff.created, diff.completed, diff.failed
                                         │
 React/TS console (read-only) ◄──────────┘  (public API only)
   /runs            run list: filters (status, agent, trigger), pagination, health badges
   /runs/:id        status, event timeline (M3 events), failure class, linked tool calls (M4), logs summary
   /diffs           pick base/candidate versions + fixture set, see status
   /diffs/:id       summary table, regression list, per-case explanation, exclusions
```

### 5.2 Interfaces

```text
POST /agents/{name}/versions      {version: "1.0.0", model: "...", prompt_ref: "sha256:...",
                                    tools: [{"name":"search_policy","version":"1.0.0"}],
                                    settings: {...}} → 201; same version again → 409 version_exists
GET  /agents/{name}/versions      immutable list with config_hash
GET  /agent-versions/{id}         full config + config_hash + created_at

POST /fixture-sets                {name, source: "rag-banking-assistant", items: [...] } or
                                  {name, generator: "rag_golden_set", subset: "all"}
                                  → 201 {id, hash}   (hash = sha256(canonical items))
GET  /fixture-sets/{id}           items paginated

POST /diffs                       {base_version_id, candidate_version_id, fixture_set_id,
                                    settings: {concurrency: 4, timeout_seconds: ...}}
                                  → 202 {diff_id, status: "queued"}
GET  /diffs?status=               list
GET  /diffs/{id}                  {id, status, base_version, candidate_version, fixture_set,
                                   provenance: {config_hashes, fixture_hash, concurrency,
                                                environment, started_at, finished_at},
                                   summary: {n_fixtures, compared, excluded, outcome_changed,
                                             new_failure, fixed_failure, latency_regression,
                                             cost_delta_sum, tokens_in_sum, tokens_out_sum,
                                             unknown_cost_n},
                                   exclusions: [{fixture_id, side, reason}],
                                   regressions: [{fixture_id, flags, explanation_codes, ...}]}
GET  /diffs/{id}/items?flag=      paginated per-case rows
GET  /diffs/{id}/items/{fixture}  single case: base/candidate run ids, outcome class, metrics,
                                  explanation codes

GET  /runs, /runs/{id}, /runs/{id}/events   existing M1/M3 contracts, reused by console
```

**Outcome classification** — each run's terminal result is normalised to one string + metrics:

| Outcome class | Meaning | Source |
|---|---|---|
| `answered` | agent produced an answer under workload rules | workload adapter (RAG project's evaluator) |
| `refused` | agent explicitly declined under policy rules | workload adapter |
| `failed` | platform failure or agent error | run status/error class |
| `timed_out` | run exceeded timeout | run status |
| `cancelled` | cancelled before terminal answer | run status |
| `unknown` | no verifiable outcome could be derived | explicit; never silently treated as success |

Workload metrics carried per case (numeric or null): `latency_ms`, `tokens_in`, `tokens_out`,
`cost_usd`, `citation_present`, `citation_precision`, and tool call counts. Absent data stays
`null`; never imputed as zero.

**Diff rules (ADR 008):**

- Same fixture set, same concurrency, same timeout, same environment recorded in provenance;
  if concurrency differs the diff is marked `uncontrolled` and no latency regression is flagged.
- Pair by fixture id; if only one side has a terminal run, the fixture is excluded with reason
  (`base_missing_run`, `candidate_timeout`, `invalid_outcome`), never counted as a zero-cost
  success.
- `outcome_changed`: outcome class differs (any direction).
- `new_failure`: base ∈ {answered, refused} and candidate ∈ {failed, timed_out}.
- `fixed_failure`: the inverse.
- `latency_regression`: candidate − base ≥ max(50 ms, 20% × base) on completed cases only.
- `cost_delta`: candidate − base where both known; if either unknown → `unknown`.
- Regression list = cases with ≥1 of {new_failure, outcome_changed, latency_regression} plus
  cost increase above the documented threshold; fixed failures are listed separately.
- Confidence intervals: only with a justified method and sufficient N; report paired counts and
  raw deltas first. No significance claim from small samples.

### 5.3 Data contract

```
agents(id uuid pk, name unique, created_at)
agent_versions(id uuid pk, agent_id fk, version text, model text, prompt_ref text,
               tools jsonb, settings jsonb, config_hash text unique?, created_at,
               unique(agent_id, version))
fixture_sets(id uuid pk, name text, source text, item_count int, hash text, created_at)
fixtures(id uuid pk, set_id fk, name text, payload jsonb, payload_hash text,
         unique(set_id, name))
diff_jobs(id uuid pk, base_version_id fk, candidate_version_id fk, fixture_set_id fk,
          status text check in (queued, running, succeeded, failed), settings jsonb,
          summary jsonb null, provenance jsonb null, error_code text null,
          created_at, started_at, finished_at)
diff_items(id uuid pk, diff_id fk, fixture_id fk, base_run_id uuid null, candidate_run_id uuid null,
           outcome_base text null, outcome_candidate text null, latency_base_ms int null,
           latency_candidate_ms int null, cost_base numeric null, cost_candidate numeric null,
           tokens_base jsonb null, tokens_candidate jsonb null,
           flags jsonb default '[]', explanation_codes jsonb default '[]',
           excluded_side text null, exclusion_reason text null,
           unique(diff_id, fixture_id))
```

`config_hash = sha256(canonical_json({version, model, prompt_ref, tools, settings}))`.
The `runs` table gains nullable `agent_version_fk` when a run comes from the registry; existing
M1-M4 rows stay valid with null.

M5-T01 implements the registry portion of this contract in migration `0010_m5_registry`:
`agents`, `agent_versions` (PostgreSQL BEFORE UPDATE/DELETE trigger enforcing immutability),
`fixture_sets`, `fixtures`, `diff_jobs` (status check `queued|running|succeeded|failed`),
`diff_items` (`unique(diff_id, fixture_id)`, run ids UUID nullable without FK so missing-run
exclusions remain explicit) and nullable `runs.agent_version_id` FK to `agent_versions`
(`ON DELETE SET NULL`). ORM rows mirror the contract; 2 PostgreSQL migration/immutability
tests verify upgrade/downgrade, constraints and trigger behaviour.

M5-T02 adds the version registry API (`src/agent_platform/versions/`, `api/versions.py`):
`POST /agents/{name}/versions` (201), `GET /agents/{name}/versions` (`{items, count}` ordered
by `created_at`, `version`, `id`) and `GET /agent-versions/{id}` (full config + `config_hash`
+ `created_at`). `config_hash` is computed over the canonical config with tools normalized and
sorted by `(name, version)`; settings are canonical JSON (object key order irrelevant), max
64 tools and 16 KiB of settings. Error contract: duplicate `(agent_id, version)` -> 409
`version_exists` (even with an identical body), unknown agent list -> 404 `agent_not_found`,
unknown/malformed version id -> 404 `agent_version_not_found`, unknown tool reference -> 422
`tool_reference_unknown`, invalid fields -> 422 `invalid_request`. Prompting convention:
`prompt_ref` is content-addressed `sha256:<64 lowercase hex>` over the UTF-8 prompt text
(`prompt_ref_for_text`); prompt text itself is not persisted. Each tool reference is exactly
`{name, version}` and must match an M4 `tool_definitions` row. Versions expose no mutation
routes (the PostgreSQL trigger also rejects UPDATE/DELETE on stored rows).

M5-T03 adds fixture sets (`src/agent_platform/fixtures/`, `api/fixtures.py`): `POST
/fixture-sets` (201 metadata), `GET /fixture-sets` (metadata list) and `GET /fixture-sets/{id}`
(metadata + paginated `items`, `limit`, `offset`, `count`). A set is created either from
explicit `{name, source?, items: [{name, payload}]}` (`source` defaults `"explicit"`) or with
`{name, generator: "rag_golden_set", subset}` where `subset` is
`all | smoke | dev | held-out | answerable | unanswerable` and `source` is
`rag-banking-assistant`. The golden source is the sibling project's
`projects/02-rag-agent/eval/golden.jsonl` (golden v2, 150 questions per its ADR 007; the
older "130-question" note in this design referred to golden v1). A verbatim LF-normalized
snapshot ships at `src/agent_platform/fixtures/data/rag_banking_golden_v2.jsonl` (SHA-256
`e434d01cc65e482eeb8712b9927b8d03333c065974c293741e52abc4c88df0bb`), packaged in the wheel and
overridable with `path=` in the loader or `RAG_GOLDEN_PATH` in deployment config. Fixtures are
named `q-001`, `q-002`, ... by source line; `smoke` is the fixed five-row subset at positions
0, 2, 5, 12, 15 (`q-001`, `q-003`, `q-006`, `q-013`, `q-016`) for deterministic tests.
`fixture_set_hash = sha256(canonical_json(sorted [{name, payload}] by name))`; it ignores the
set name, source, row ids, timestamps and input item order, and changes iff an item name or
payload changes. Item payloads must be JSON objects of at most 16 KiB canonical JSON, max
5,000 items, unique names. `GET` pagination validates `limit` (default 20, max 100) and
`offset >= 0`; unknown/malformed set id -> 404 `fixture_set_not_found`; invalid modes or
fields -> 422 `invalid_request` (or FastAPI 422). `scripts/seed_fixtures.py` seeds the golden
snapshot idempotently by content hash and supports `--dry-run`, `--subset`, `--path`, `--name`.

M5-T04 adds the async diff job service, worker and API (`src/agent_platform/diff/`,
`api/diffs.py`, `python -m agent_platform.diff.worker`): `POST /diffs` -> 202
`{diff_id, status: "queued"}`, `GET /diffs?status=`, `GET /diffs/{id}` (basic job document).
`settings` accepts only `concurrency` (default 4, 1..32), `timeout_seconds` (default
`RUN_DEFAULT_TIMEOUT_SECONDS`, 1..3600), `max_attempts` (default `RUN_DEFAULT_MAX_ATTEMPTS`,
1..10) and `wait_timeout_seconds` (default `DIFF_DEFAULT_WAIT_TIMEOUT_SECONDS` = 600, max
7200). Unknown keys/values -> 422 `invalid_request`; unknown/malformed base/candidate version
-> 404 `agent_version_not_found`; unknown fixture set -> 404 `fixture_set_not_found`; unknown
diff/status -> 404 `diff_not_found` / 422 `invalid_request`. Queue dispatch failure -> 503
`queue_unavailable` while the job stays durably `queued`.

The diff worker runs on its own RQ queue `diffs` (`DIFF_WORKER_ENABLED=true`, compose service
`diff-worker`; main worker stays on `runs`). It atomically claims `queued -> running` via a
guarded update (`expected_status`), creates a base run and a candidate run per fixture in the
fixture set with `trigger_type="diff"`, `agent_version_id` linked to the immutable version
row, deterministic idempotency keys `diff:<diff_id>:<base|candidate>:<fixture_id>`, and the
same timeout/max-attempt settings, then dispatches runs on the `runs` queue within a bounded
concurrency window (alternating base/candidate order per fixture pair). It waits until all
runs are terminal or `wait_timeout_seconds` elapses; non-terminal runs at the bound are
cancelled and recorded as explicit exclusions (`base_timeout` / `candidate_timeout`).
`diff_items` persist the base/candidate run links per fixture (plus exclusions), and job
`summary`/`provenance` record counts, config hashes, fixture hash, concurrency/timeout/
attempt/wait settings, runner environment and timestamps. A diff reaches `failed` with
`base_run_failures` when no base run succeeded, with `candidate_run_failures` when no
candidate run succeeded, or with `queue_unavailable` / missing-reference codes; partial
failures on a side still allow `succeeded` and keep failed run links for T05/T06 comparison.
Duplicate delivery after a terminal state is a `skipped` no-op; T05 enriches outcome/flags
and T06 enriches the API view. `runs` now also exposes nullable `agent_version_id` in
`RunOut`.

M5-T05 adds paired comparison (`src/agent_platform/diff/compare.py`, wired into `DiffWorker`
before `diff_items` are persisted): outcomes normalize to the six ADR 008 classes from run
status/output (`succeeded` without an explicit outcome is `answered`; an invalid/unknown
outcome produces an explicit `invalid_outcome` exclusion), latency comes from run
start/finish, and cost/tokens are summed from `model_calls` (any missing/`tokens_unknown`
usage stays `null`; no rows means unknown). `compare_pair` emits flags `outcome_changed`
(always when classes differ), `new_failure` / `fixed_failure`, `latency_regression`
(`delta_ms >= max(50, 20% of base)` on completed `answered`/`refused` pairs, inclusive
boundary) and `cost_delta` (positive candidate-minus-base cost), with explanation codes
`outcome_changed`, `new_failure`, `fixed_failure`, `latency_regression`,
`latency_uncontrolled`, `latency_unknown`, `cost_delta_above_threshold`, `cost_unknown`
and `tokens_unknown`. If base/candidate concurrency differs the pair is uncontrolled:
`latency_regression` is suppressed and `latency_uncontrolled` explains the suppressed
threshold crossing. `build_summary` reports `n_fixtures`, `compared`, `excluded`,
`outcome_changed`, `new_failure`, `fixed_failure`, `latency_regression`, `cost_delta_sum`
(6dp money string), `tokens_in_sum`, `tokens_out_sum` (paired candidate-minus-base deltas),
`unknown_cost_n`, `unknown_tokens_n`, `answered_base`, `answered_candidate`,
`base_succeeded`, `candidate_succeeded` and `deadline_reached`; any unknown compared pair
makes the affected sum `null` instead of undercounting/zero-filling. Provenance records
`concurrency_base`, `concurrency_candidate`, `uncontrolled` and
`latency_threshold: {min_ms: 50, relative_percent: 20}`.

M5-T06 exposes the persisted diff evidence through the API (`api/diffs.py`,
`diff/service.py`, `diff/errors.py`). `GET /diffs/{id}` and list rows include `exclusions`
from `diff_items.excluded_side`/`exclusion_reason` as `{fixture_id, side, reason}`,
`regressions` as `{fixture_id, flags, explanation_codes}` for compared items with
`outcome_changed`/`new_failure`/`latency_regression`/`cost_delta` (items whose only
regression signal is `fixed_failure` are listed separately), and `fixed_failures` using the
same shape; queued and failed jobs return valid empty lists when no items exist while
preserving persisted summary/provenance/error_code. `GET /diffs/{id}/items` returns
`{items, limit, offset, count}` ordered by fixture name/id, validates `limit` (default 20,
max 100), `offset >= 0` and `flag` in `outcome_changed|new_failure|fixed_failure|
latency_regression|cost_delta` (unknown flag -> 422 `invalid_request`), filters by flag and
counts the filtered set. Each `DiffItemOut` exposes id, diff_id, fixture_id/fixture_name,
base/candidate run ids, outcomes, nullable latency, cost as 6dp string, tokens, flags,
explanation codes and exclusion fields. `GET /diffs/{id}/items/{fixture}` accepts a fixture
id or fixture name; unknown diff -> 404 `diff_not_found`, unknown item -> 404
`diff_item_not_found`.

M5-T07 scaffolds the static console in `console/` (Vite 7, React 19, TypeScript 5.9,
ESLint 9 flat config, Vitest 5): runtime configuration is loaded from `/config.js` via
`window.__CONSOLE_CONFIG__` (`apiBaseUrl` required and normalized, `apiToken` optional;
missing/malformed config renders a configuration error screen, and no token is baked
into the build). `src/api/client.ts` is the typed REST client (bearer header when token
set, query builder, JSON POST for diff creation, abort propagation, `ApiError` mapping
for `error.code`/`message`/`details`, non-JSON/network failures) with types for runs,
events, tool-call history, versions, fixture sets, diffs and diff items. `src/App.tsx`
provides the layout shell and routes `/runs`, `/runs/:runId`, `/diffs`, `/diffs/:diffId`
plus `/` -> `/runs` and a not-found page, with accessible skip link/nav/main/footer
(show runtime API base, never token), light/dark tokens and visible focus; page bodies
are placeholders until M5-T08..T10. CI `lint-test` runs console `npm ci`, lint,
`tsc --noEmit`, Vitest and build. `console/README.md` documents commands/config.

M5-T08 adds the `/runs` list view. `GET /runs` accepts a validated `trigger_type`
filter (`api|chat|cron|webhook|diff`; unknown -> 422 `invalid_request`) beside
`status`/`agent_name`, backed by SQL and in-memory repositories. The console reads
filters from the URL (`status`, `agent`, `trigger`, `offset`), sends them as
`status`/`agent_name`/`trigger_type` with `limit=20` and `offset`, applies filters
at offset 0, resets all filters, and paginates with Previous/Next while reporting
`Showing X–Y of Z runs` and `Page N of M`. States are distinct: loading panel,
empty message, error alert with API code/message and Retry, and stale rows are
never shown as current (previous requests are aborted on filter change). Status
badges show text, a glyph and a tone (never colour-only); hostile agent names
render as text. Story-like fixtures live in `console/src/fixtures/runs.ts`;
component tests in `console/src/pages/RunsPage.test.tsx` + `StatusBadge.test.tsx`.
Playwright e2e (`console/e2e/runs-list.spec.ts`) runs against a deterministic
Node harness (`console/e2e/server.mjs`) serving `dist/`, runtime `/config.js` and
a seeded mock API (filters, pagination, empty/error/retry, XSS text rendering);
CI `lint-test` installs Chromium and runs `npm run e2e`.

M5-T09 adds the `/runs/:runId` detail view. It loads the run, the full event
history via cursor pagination (`limit=100`, `after_seq` until `count` is
covered; rows deduped and sorted strictly ascending by `seq`, so unordered pages
never reorder the timeline) and the sanitised tool-call history independently, so
a timeline failure keeps the run summary and tool calls visible (partial state).
The summary shows status, agent/version, trigger, attempt/max, error class
(`None` when absent), error message when present, trace id and UTC timestamps.
The timeline is an ordered list (`aria-label="Event timeline"`, `data-seq`, type,
`from → to`, attempt, code/message, time) with loading, empty and error+Retry
states. Tool calls render as a compact table (step, tool+version, status, policy
effect/reason, latency ms, output bytes, error code) with loading, empty and
error+Retry states; raw `result_summary`/`args_summary` and run `output` are
never rendered. Native links/buttons and focus-visible styles keep it keyboard
operable; the breadcrumb `Back to runs` link is the first tab stop. Helpers
`src/lib/events.ts` (`sortEventsBySeq`) and `src/lib/errors.ts` (`describeApiError`).
Vitest tests: `src/lib/events.test.ts` (2) + `src/pages/RunDetailPage.test.tsx` (6).
Playwright `e2e/run-detail.spec.ts` (4 tests) covers shuffled-timeline ordering,
compact tool calls + hidden raw output, partial failure + retry, unknown run
error + back to runs, and keyboard Tab navigation; `e2e/server.mjs` serves
`/api/runs/{id}`, `/events`, `/tool-calls` fixtures.

M5-T10 adds the diff views. `/diffs` loads versions for an agent name (default
`rag-banking-assistant`, `GET /agents/{name}/versions`), fixture sets
(`GET /fixture-sets`) and recent diffs (`GET /diffs`), each with independent
loading/empty/error+Retry states. The create form picks base version, candidate
version, fixture set and concurrency (1..32, default 4), rejects missing choices
and identical base/candidate client-side, posts
`{base_version_id, candidate_version_id, fixture_set_id, settings:{concurrency}}`
to `POST /diffs`, shows API errors with code/message, and navigates to
`/diffs/{diff_id}`. `/diffs/:diffId` loads `GET /diffs/{id}` and polls every
second while `queued`/`running` (manual `Refresh status` too); pending explains
results arrive when the worker finishes, failed shows the `error_code` alert
without summary/items, and load errors offer Retry. Succeeded diffs render
provenance (config hashes, fixture hash, concurrency sides, uncontrolled,
latency threshold `min_ms / relative_percent`, environment, timeout/max
attempts, timestamps), summary over all design keys (null -> `—`, never
zero-filled), regressions, separate fixed failures, exclusions and paginated
diff items from `GET /diffs/{id}/items?limit=20&offset=&flag=` with flag filter
(resets offset) and Previous/Next (`Showing X–Y of Z items`, `Page N of M`).
Each item row has `Explain`, which fetches `GET /diffs/{id}/items/{fixture_id}`
and shows outcomes, base/candidate run links, latency, cost, tokens
(`in X / out Y`), flags, explanation codes and exclusion fields with
loading/error+Retry and Close. `DiffsPage.test.tsx` (5) + `DiffDetailPage.test.tsx`
(7) + `e2e/diff-flow.spec.ts` (3: create flow pending→auto-poll result→case
explanation, list→failed diff→back, flag filter) cover the views.

M5-T11 adds the accessibility pass. `@axe-core/playwright` runs WCAG 2 A/AA
and 2.1 A/AA scans in `console/e2e/accessibility.spec.ts` over `/runs`,
`/runs/:id`, `/diffs`, `/diffs/:id`, the run error and partial-timeline states
and the failed-diff state, plus dark-scheme `/runs` and diff detail: **0 axe
violations**. Additional e2e tests verify every status badge has both label and
glyph text (never colour-only), keyboard-only filtering/apply/reset and
pagination, diffs-page focus order, and keyboard open/close of the case
explanation and timeline retry. The manual checklist is recorded in
`console/A11Y_CHECKLIST.md` (labels, names, landmarks, focus order, visible
focus, keyboard operation, light/dark contrast, non-colour status cues, error
context, tables, untrusted text, known limitations: no screen-reader manual
session, no 200%/320 px zoom pass yet, filter-form remount returns focus to the
first control, no keyboard trap; no critical issues found).

M5-T12 adds the real two-version comparison path. `src/agent_platform/workloads/rag.py`
(`RagWorkloadRunner`, `RagProjectEvaluator`, `RUNNER=rag`, `RAG_PROJECT_PATH`) is a thin
adapter over the sibling RAG project: it reads the immutable version via
`runs.agent_version_id`, strictly validates `workload=rag-banking-assistant`, chunking,
`retrieval_k` and `min_overlap` settings, calls the real `ExtractiveAnswerer` over the RAG
corpus and returns bounded `answered`/`refused` outcomes. The optional `rag` extra supplies
`numpy`/`rank-bm25`/`fastembed`/`pymupdf`; `RagProjectEvaluator` caches indexes per
`(chunking, model)` and is reused within a worker process. `RQ_SIMPLE_WORKER` (and Windows)
selects RQ `SimpleWorker` so the cache survives per-run jobs; diff jobs get a 7300 s RQ
timeout so long wait bounds are not killed by RQ's 180 s default.
`scripts/run_real_version_diff.py` pre-registers baseline `1.0.0` (`min_overlap=0.3`) vs
candidate `1.1.0` (`min_overlap=0.95`; expected answered -> refused regressions), runs both
on the full 150-question golden set through the public API, and saves raw evidence. Measured
diff `3628da47-d6bb-4ca6-92b9-d94a505e2916`: both sides 150/150 succeeded, 150 compared,
0 excluded, 44 `outcome_changed` (all answered -> refused; answered 120 -> 76), 30
unanswerable refused on both sides, `new_failure` 0, `fixed_failure` 0,
`latency_regression` 1 (q-057 31 -> 97 ms; single sample, no significance claim), 45
regressions total; cost/tokens unknown (null sums, `unknown_cost_n`/`unknown_tokens_n` 150)
because the extractive answerer makes no LLM calls. Run took ~48.6 s (script 49.4 s). Tests:
new `tests/unit/test_rag_workload_runner.py` (26),
`tests/unit/test_run_real_version_diff_script.py` (5), `tests/unit/test_queue_schedule.py`
(+2).

M5-T13 ships the static console service and closes the milestone. `console/Dockerfile`
builds `dist/` in a `node:22-alpine` stage (`npm ci && npm run build`, which includes the
bundle secret/HTML scan in `scripts/check-bundle.mjs`) and serves it from
`nginxinc/nginx-unprivileged:1.27-alpine` as uid 101 on port 8080. `40-console-config.sh`
generates `/usr/share/nginx/html/config.js` at container start from
`CONSOLE_API_BASE_URL` (default `/api`) and `CONSOLE_API_TOKEN` (default empty, JSON
escaped); `nginx.conf` adds SPA fallback, `no-store` for `/config.js`, immutable caching for
hashed assets, security headers, `/healthz`, and a same-origin `/api/` proxy to `api:8000`.
`docker-compose.yml` adds the `console` service (`8088:8080`, depends on API healthy, with
healthcheck). CI `compose-smoke` waits for both API readiness and console `/healthz`, and
`scripts/smoke.py` `check_console` verifies the HTML shell, config, built asset, API proxy
and forbidden secret/URL patterns in the served config+bundle. Locally `docker compose up -d
--build` plus the smoke script passed with `console smoke: ok`. `reports/version_diff.md` and
`reports/console_e2e.md` are complete; ADR 008/009 are accepted with Spec vs reality tables;
§9 open questions are resolved and §10 below records the spec-to-reality deltas; M5 milestone
gate is 8/8 and reports are 12/15.

### 5.4 Failure modes

| Failure | Detected by | System behavior | User sees | Test |
|---|---|---|---|---|
| base version runs fail wholesale | terminal statuses after wait bound | diff `failed`, `error_code=base_run_failures`; partial excluded counts retained | readable failed state | `test_diff_failed_when_base_all_fail` |
| one fixture missing on one side | join over fixture ids | excluded with reason, listed in `exclusions` | visible, never silently zero | `test_diff_excludes_missing_run` |
| candidate cheaper because it answered fewer questions | per-case outcome classes | `outcome_changed`/`new_failure` rows dominate; summary shows answered counts both sides | reviewer sees the trade | `test_diff_cheaper_but_worse_is_not_improvement` |
| unknown cost/tokens | null propagation | summary counts `unknown_cost_n`; deltas null not 0 | `unknown` badge | `test_diff_unknown_is_not_zero` |
| diff requested while versions still running | state check | 409 `runs_incomplete` or returns `running` status with pending flag (choose per API) | pending state | `test_diff_pending_state` |
| duplicate POST /diffs for same pair+fixture | optional idempotency key | returns existing pending/succeeded job if exact same inputs | same id | `test_diff_idempotent` |
| large fixture set | pagination | items paginated, max page size enforced | fast list | `test_diff_items_pagination` |
| console API down / slow | fetch error/timeout state | error panel with retry; no blank page | error message | `playwright_api_error_state` |
| API returns partial run list | rendering | loading/empty/error states distinct; no stale data shown as current | correct states | `playwright_states` |
| XSS via run/agent name in console | React escaping + tests | text rendered, never HTML injection | none | `playwright_no_dangerous_html` |
| event timeline unordered after SSE reconnect | cursor by seq from API | timeline strictly ordered by seq | correct order | `playwright_timeline_order` |
| keyboard-only user | tab order, labels | all actions reachable; status not color-only | accessible | `playwright_a11y_basics` |

## 6. Rollout and rollback

- Additive migration for new tables + nullable `runs.agent_version_fk`. Old clients unaffected.
- Console is a static bundle served by its own compose service; enabling/disabling it is removing
  a container, not changing API behaviour. Console reads only public API; no DB credentials exist
  in the browser bundle.
- Rollback: stop diff worker, revert image; pending diffs remain `queued` and can be re-run.
  Diff rows are immutable evidence; re-running creates a new diff id.
- Feature flags: `DIFF_WORKER_ENABLED`, `CONSOLE_ENABLED`.

## 7. How we will know it works

| Metric | Definition | Measured on | Threshold | Where recorded |
|---|---|---|---|---|
| Diff completeness | fixtures compared + excluded == total, no silent zeros | integration + unit | 100% | `version_diff.md` |
| Regression detection | each regression flag has a fixture with that behaviour | unit tests + two real RAG versions | every flag exercised by a real or fixture case | `version_diff.md` |
| Real versions | two `rag-banking-assistant` versions run under controlled config | golden set (documented subset or full) | both complete; ≥1 regression found or honest negative result documented | `version_diff.md` |
| Provenance | every diff stores config hashes, fixture hash, concurrency, environment | API inspection test | 100% | `version_diff.md` |
| Console e2e | run list, run detail timeline, diff selection/result, all states | Playwright in CI | green | `console_e2e.md` |
| Accessibility basics | labels, focus order, contrast, non-color status cues | Playwright + manual checklist | no critical issues | `console_e2e.md` |
| Type safety | `tsc --noEmit` + lint + production build | CI | green | CI log |
| Regression | M1-M4 suites remain green | CI | green | CI log |

## 8. Risks

| Risk | Likelihood | Impact | Mitigation | Early signal |
|---|---|---|---|---|
| Lining up two real RAG agent versions is harder than expected (versioned config not existing yet) | medium-high | M5 slips | define version config as a thin adapter over 02's parameters (model/prompt/retrieval settings) and run identical fixtures; do not rebuild the RAG app | > 1 day spent on adapter with no running diff |
| LLM-judge metric self-graded | medium | over-claim | label judge metric with calibration status; never present as ground truth; keep typed outcomes primary | report says "score improved" without judge caveat |
| Small N significance | medium | credibility | paired counts + raw deltas first; CIs only with justified method | p-values from < 30 pairs |
| Frontend scope creep | medium | milestone slips | three views only: run list, run detail, diff; no admin/editing; no chart builder | new route added beyond the three |
| Playwright flakes in CI | medium | red CI | deterministic seeded fixture data; wait on API responses not arbitrary sleeps; retries only for infrastructure | test fails then passes without code change |
| Console leaks data via bundle or logs | low | security | static bundle has no secrets; API token from env at runtime; test bundle for secret patterns | token string in dist/ |
| Diff worker starvation under load | low | slow diffs | diffs are queued RQ jobs with own queue name; bounded concurrency; report queue wait | diff jobs wait behind long runs |

## 9. Open questions

- [x] Which two versions of `rag-banking-assistant` do we compare? Baseline `min_overlap=0.3`
  vs deliberate change `min_overlap=0.95` (stricter refusal expected to turn answered
  questions into refusals); documented before running in M5-T12 preregistration.
- [x] Full 130 questions or a documented subset for the report? Full golden v2 (150
  questions, 120 answerable + 30 unanswerable) measured in 48.6 s, under the 10 min bound.
- [x] Should the console show tool calls (M4) in the run detail timeline? Default: yes, as a
  compact list, no raw tool outputs. Implemented in M5-T09 (`Tool calls` table with step,
  tool/version, status, policy effect/reason, latency, output bytes, error code; raw
  `result_summary`/`args_summary`/run output never rendered).
- [x] Is a diff "idempotency key" needed? Default: no for v1; duplicate clicks create two jobs,
  which is harmless but should be deduplicated by UI disable. Implemented: `POST /diffs` has
  no idempotency key; the create form disables its submit button while the request is in flight.
- [x] Does the diff worker need to run candidate and base concurrently to control for time of day
  / provider drift? Default: sequential per fixture, alternated order, recorded. Implemented in
  `DiffWorker`: base/candidate runs are created per fixture with alternating dispatch order,
  bounded by the `concurrency` window, and environment/settings are recorded in provenance.

## 10. Spec vs reality

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| Golden fixture set is the RAG 130-question set | RAG golden v2 is 150 questions (120 answered + 30 unanswerable); the 130-question note referred to golden v1 | Loader snapshots golden v2 (`src/agent_platform/fixtures/data/rag_banking_golden_v2.jsonl`, SHA-256 `e434d01c...88df0bb`); real diff runs all 150 | 008 |
| Diff API contract `POST /diffs` with concurrency/timeout settings; `GET /diffs/{id}` pending/running/succeeded/failed; per-case and explanation endpoints | Implemented as designed, with settings extended to `max_attempts` and `wait_timeout_seconds`; `DiffItemOut` also exposes cost as 6dp string, nullable tokens, flags, explanation codes and exclusion fields; `regressions` and `fixed_failures` are separate lists | Additional persisted columns/keys (`run_ids`, exclusion fields, cost/tokens, `uncontrolled`) were required to make exclusions/unknowns/explanations inspectable; no idempotency key in v1 | 008 |
| "Same environment" recorded in provenance; cost/token metrics carried per case | Environment is recorded as the workload runner name (`rag`) plus concurrency/timeout/attempts; there is no host fingerprint in the diff provenance. Cost/tokens come from `model_calls`; the real extractive RAG workload records none, so all 150 pairs are unknown/null | Provenance records runner/env string and controlled settings; unknown cost/tokens remain null with `unknown_cost_n`/`unknown_tokens_n` counts; a future LLM workload can supply usage | 008 |
| Console is a static React/TS/Vite bundle served by nginx; no secrets in bundle; three views; axe/a11y basics | Implemented; also added a same-origin `/api/` reverse proxy in nginx and a runtime-generated `/config.js` entrypoint; Node 22 in Docker/CI vs Node 26 locally; 45 Vitest + 22 Playwright tests, 0 axe violations; known manual-a11y gaps (no screen-reader session, no zoom pass, filter remount focus) | Added console service to compose/smoke; bundle scan runs in `npm run build` and `scripts/smoke.py`; no screenshots/GIF committed | 009 |
| `runs.agent_version_fk` nullable FK in contract | Implemented as `runs.agent_version_id` UUID FK to `agent_versions` (`ON DELETE SET NULL`) in migration `0010_m5_registry` | Name follows the existing `_id` convention; nullable keeps M1-M4 rows valid | - |
| Failure: "diff requested while versions still running -> 409 `runs_incomplete` or running pending flag" | Diff jobs always create fresh run sets, so version runs cannot already be in flight; pending diffs return `queued`/`running` status and items lists are empty until succeeded | No `runs_incomplete` error path needed; documented in API tests | - |
| Feature flags `DIFF_WORKER_ENABLED`, `CONSOLE_ENABLED` | `DIFF_WORKER_ENABLED` exists for the dedicated diff worker; there is no `CONSOLE_ENABLED` flag — the console is a separate compose service that can be stopped/omitted | Compose service itself is the enable/disable switch; no backend flag added | 009 |
