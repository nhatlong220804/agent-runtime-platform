# M5 — Version Diff and Read-Only Web Console

| Field | Value |
|---|---|
| Status | complete - M5-T01..T13 done (13/13 tasks): registry migration `0010_m5_registry` + version registry API + fixture-set loader/API + async diff job API/worker + paired comparison rules + diff detail exclusions/regressions and paginated items API + console scaffold + runs list view + run detail view + diff view + accessibility pass (axe WCAG A/AA clean, keyboard e2e, manual checklist) + real two-version RAG diff (`RUNNER=rag`, preregistered baseline vs stricter-overlap candidate, 150/150 compared, 44 outcome regressions) + static console service in compose/smoke + reports `version_diff.md`/`console_e2e.md` + ADR 008/009 accepted + Spec vs reality |
| Milestone | M5 of 6 |
| Objective | Compare two agent versions with explainable regressions and expose run diagnostics through a safe, small console |
| Dependencies | M1-M4 gates passed |
| Design | [005-version-diff-console.md](../design/005-version-diff-console.md) |
| ADRs | [008-diff-semantics](../adr/008-diff-semantics.md), [009-console-stack](../adr/009-console-stack.md) |
| Reports | `reports/version_diff.md`, `reports/console_e2e.md` (complete, M5-T13) |
| Effort | 6-9 focused sessions; run the two real versions on the golden set early |

## 1. Why this slice

A meaningful diff lines up equivalent runs and compares outcomes, duration, cost-related
signals and regressions; it does not subtract two averages and call every change an
improvement. The console shows diff results and the run-status view with activity log.

## 2. Scope

**In scope**

- Agent/version registry with immutable model/prompt/tool configuration and `config_hash`.
- Fixture sets derived from `rag-banking-assistant`'s 130-question golden set plus small
  deterministic fixtures for tests; fixture-set content hash in every diff.
- Diff job: runs base and candidate on the same fixture set under controlled conditions (or
  accepts a documented controlled run-set reference), persists provenance, per-case rows,
  summary, exclusions.
- Regression classification with explanation codes: new failure, fixed failure, outcome changed,
  latency regression, cost/token delta, missing data, unknown.
- Diff API (async job, typed states) and per-case drill-down.
- React + TypeScript console (Vite, static bundle, read-only): run list/status, run detail with
  event timeline and linked tool calls, diff selection/result, per-case explanation; loading,
  empty, error and partial states distinct.
- Playwright e2e in CI; `tsc --noEmit`, lint, production build; basic accessibility checks.
- Reports: `version_diff.md` (two real `rag-banking-assistant` versions under controlled config;
  ≥1 regression found or an honest negative result), `console_e2e.md`.

**Out of scope**

- Notebook replacement, chart builder, leaderboard across unrelated workloads, editing/admin UI,
  causal claims from uncontrolled comparison, or claiming LLM-judge outcomes are independently
  human validated.
- Fixing the RAG project's quality numbers; M5 compares them.

## 3. Deliverables

| Deliverable | Path | Done when |
|---|---|---|
| Agent/version registry | `src/agent_platform/versions/` + migration | immutable rows; `config_hash`; duplicate version 409 |
| Fixture sets | `src/agent_platform/fixtures/` + seed script | golden-set loader; content hash; items paginated |
| Diff worker + API | `src/agent_platform/diff/` | async job states; provenance; paired compare; exclusions explicit; unknown never zero |
| Console app | `console/` (React + TS + Vite) | three views; all states; typed API client |
| Console service | `console/Dockerfile`, nginx config, compose entry | static bundle served; no secrets in bundle |
| E2E tests | `console/e2e/` Playwright | run list, timeline order, diff flow, error/empty/loading, a11y basics |
| Reports | `reports/version_diff.md`, `reports/console_e2e.md` | complete with measured/worse/decision/next |

## 4. Task breakdown

| ID | Slice | Task | Done when |
|---|---|---|---|
| M5-T01 | S1 Registry | Migration: `agents`, `agent_versions` (immutable), `fixture_sets`, `fixtures`, `diff_jobs`, `diff_items`, nullable `runs.agent_version_id` | upgrade/downgrade; immutability test |
| M5-T02 | S1 Registry | Version API: create (config hash), get, list; prompting/prompt-ref convention; tool list references M4 tool definitions | contract tests; same config → same hash |
| M5-T03 | S1 Fixtures | Fixture-set loader from RAG golden set (source file path documented); canonical hash; deterministic fixture subset for tests | hash changes iff items change; items pagination |
| M5-T04 | S2 Diff | Diff job worker (RQ queue `diffs`): create base + candidate run sets with controlled settings; wait bound; handle failures | status machine queued→running→succeeded/failed; partial failure rule tested |
| M5-T05 | S2 Diff | Paired comparison: outcome classes, latency, tokens/cost, flags & explanation codes; latency threshold rule; uncontrolled rule | unit truth table; cheaper-but-worse test; unknown-not-zero test |
| M5-T06 | S2 Diff | Provenance + exclusions persisted and returned by `GET /diffs/{id}`; items pagination + `flag=` filter | API contract tests incl. pending/failed/excluded |
| M5-T07 | S3 Console | Vite + React + TS scaffold; typed API client; layout shell with routes `/runs`, `/runs/:id`, `/diffs`, `/diffs/:id`; runtime API base + token config | `tsc --noEmit`, lint, build green |
| M5-T08 | S3 Console | Runs list: filters (status, agent, trigger), pagination, status badges, loading/empty/error states | component tests + story-like fixtures; e2e list |
| M5-T09 | S3 Console | Run detail: status, error class, event timeline ordered by seq, linked tool calls compact list; no raw tool outputs | e2e timeline order; keyboard operable |
| M5-T10 | S3 Console | Diff view: pick base/candidate/fixture set, submit, see provenance/summary/regression list/exclusions, open per-case explanation | e2e diff flow; pending/failed states |
| M5-T11 | S3 Console | Accessibility pass: labels, focus order, contrast, non-colour-only status cues; axe checks | e2e a11y green; manual checklist recorded |
| M5-T12 | S4 Real Compare | Run two real `rag-banking-assistant` versions (documented before running: baseline vs a deliberate change; expected direction) | both complete; diff persisted; ≥1 regression or honest negative result with explanation |
| M5-T13 | S4 Report | `reports/version_diff.md` + `reports/console_e2e.md`; ADR 008/009 accepted; Spec-vs-reality | reports complete; M1-M4 suites green; console in compose smoke |

## 5. Contracts (summary; full detail in design)

```text
POST /agents/{name}/versions   -> 201 | 409 version_exists
GET  /agents/{name}/versions
POST /fixture-sets             -> 201 {id, hash}
POST /diffs                    -> 202 {diff_id, status: queued}
GET  /diffs?status=            -> list
GET  /diffs/{id}               -> {status, provenance, summary, exclusions, regressions}
GET  /diffs/{id}/items?flag=   -> paginated per-case rows
GET  /diffs/{id}/items/{fixture} -> base/candidate run ids, outcomes, metrics, explanation codes
```

Diff rules: same fixture set, controlled concurrency/timeout/environment; `uncontrolled` mark
disables latency flags; pair by fixture id; missing/invalid runs are explicit exclusions;
`outcome_changed` always flagged; `new_failure` / `fixed_failure` from outcome classes;
`latency_regression` when `delta_ms >= max(50 ms, 20% of base)` on completed cases; `cost_delta`
with unknown propagation; unknown cost/tokens never zero. Report paired counts and raw deltas
first; CIs only with justified method; no significance claims from small samples.

## 6. Test matrix

| Area | Cases |
|---|---|
| Registry | immutable version; config hash stability; duplicate 409; unknown version 404 |
| Fixture sets | canonical hash; pagination; subset determinism |
| Diff job | states queued/running/succeeded/failed; base-all-fail; one-side-missing excluded; timeout during diff; duplicate diff idempotent |
| Diff rules | outcome_changed; new_failure; fixed_failure; latency threshold at boundary (just below/at/above); uncontrolled disables latency flag; unknown cost is null; cheaper-but-worse is not improvement |
| API | pending diff shape; items pagination; `flag=` filter; 404s |
| Console e2e | run list (filters + empty + error); run detail timeline strictly ordered by seq; diff selection + result + per-case; loading/error/empty states; keyboard-only navigation; axe basics |
| Security | no secret string in bundle; no `dangerouslySetInnerHTML` on API-controlled fields; API token from runtime config |
| Regression | M1-M4 suites remain green; compose includes console |

## 7. Acceptance gate

- [x] immutable version/config provenance and fixture identity are stored;
- [x] two actual versions of `rag-banking-assistant` execute in controlled conditions;
- [x] outcome/latency/cost/error comparisons include per-case explanations and exclusions;
- [x] regression thresholds and missing-data behaviour have unit tests;
- [x] API contract covers new, pending, failed and incomplete diff states;
- [x] console shows run status/timeline/diff with robust loading/error/empty states;
- [x] Playwright and lint/typecheck/build pass in CI;
- [x] report shows at least one found regression or an honest negative result.

**Gate: 8 / 8 passed (2026-12-24).** Evidence: `reports/version_diff.md`,
`reports/console_e2e.md`, `docs/adr/008-diff-semantics.md` (accepted),
`docs/adr/009-console-stack.md` (accepted), design 005 §10 Spec vs reality, CI run on the
M5-T13 push (`lint-test`, `integration`, `compose-smoke`).

## 8. Evidence to publish

Architecture of the comparison data flow; anonymised diff sample; per-case regression
explanation; console screenshot/GIF; Playwright output summary; limitation notes on outcome
quality and statistics; the two-version definition and the expected direction stated before the
run.

## 9. Review lens

| They will check | Passing looks like | What fails review |
|---|---|---|
| Paired comparison vs averages | per-case rows; exclusions; provenance | only global means reported |
| Confounders | concurrency/timeout/environment recorded; uncontrolled flag | latency claim after changing concurrency silently |
| Missing data | `unknown` distinct from failure; explicit exclusions | missing run counted as zero-cost success |
| Cheaper-but-worse | fewer answered questions visible; new_failure dominates | "candidate is 20% cheaper" without answer counts |
| Statistical honesty | paired counts + raw deltas; CIs only with justified method | p-values from tiny N; "significant" without method |
| Console trust boundary | static bundle, public API only, runtime token, no DB creds | token or DB URL baked into bundle; admin mutations in a read-only console |
| Frontend quality | loading/empty/error/partial states; typed API; keyboard nav; a11y | only happy path; `any`-typed API layer |
| E2E determinism | seeded fixtures; waits on API contract not sleeps | flaky Playwright tolerated by retries |

**Design-review questions:** why is a paired fixture comparison more informative than comparing
two global averages; what invalidates a latency comparison between two versions; how do you
handle a candidate that is cheaper because it answered fewer questions; why must outcome unknown
differ from failure; which regressions deserve an API warning versus a release-blocking gate.

## 10. Risks & mitigations

| Risk | Mitigation | Early signal |
|---|---|---|
| Two real RAG versions hard to line up | thin adapter over 02's parameters (model/prompt/retrieval settings); run identical fixtures; don't rebuild the RAG app | > 1 day on adapter with no diff |
| Judge metric self-graded | calibration status labelled; typed outcomes primary | "score improved" without judge caveat |
| Small-N significance | paired counts first; CIs only with justified method | p-values from < 30 pairs |
| Frontend scope creep | three views only; no admin/editing/chart builder | new route beyond run list/detail/diff |
| Playwright flakes | seeded data; wait on API responses; no arbitrary sleeps | test passes on rerun without code change |
| Bundle leaks secrets | runtime token; bundle scanned for secret patterns in test | token string in `dist/` |
| Diff worker starvation | separate RQ queue name; bounded concurrency; queue wait reported | diffs wait behind long runs |

## 11. Design review questions

1. Why is a paired fixture comparison more informative than comparing two global averages?
2. What invalidates a latency comparison between two versions?
3. How do you handle a candidate that is cheaper because it answered fewer questions?
4. Why must outcome unknown differ from failure?
5. Which regressions deserve an API warning versus a release-blocking gate?

## 12. Hand-off to M6

- Console static bundle is delivered in M5-T13: `console/Dockerfile` (Node 22 build stage,
  unprivileged nginx 101 on port 8080), `nginx.conf` (SPA fallback, `/config.js` no-store,
  `/api/` same-origin proxy), compose `console` service on `8088:8080`, runtime config from
  `CONSOLE_API_BASE_URL`/`CONSOLE_API_TOKEN` (empty default). M6 audits images under the
  multi-stage D10 checklist and confirms the bundle/API-base/no-secrets properties.
- SLO: diff job completion time (~48.6 s for 150 fixtures on local RAG with `concurrency=4`)
  and console availability are candidate SLO rows for M6; `scripts/smoke.py` checks console
  `/healthz`, config, asset, proxy and forbidden patterns in compose smoke.
- Playwright CI: `lint-test` builds the console, installs Chromium and runs 22 Playwright
  tests against the deterministic Node harness (`console/e2e/server.mjs`); compose smoke
  covers the real container wiring.
- Known limitations list for README/release review: small fixture N (150 single sample, no
  CIs), outcome classes are `answered`/`refused` only (no answer-quality metric), one model /
  one threshold change, cost/tokens unknown for the extractive RAG workload, latency is
  single-sample end-to-end; no distributed rate-limit quota, mock-API Playwright e2e, manual
  a11y gaps (no screen-reader session, no 200%/320 px zoom pass), no JS bundle budget.
