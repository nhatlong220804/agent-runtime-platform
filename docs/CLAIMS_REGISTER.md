# Claims Register

Every measurable or comparative claim this project may put in README, docs or release notes
must appear here **before** it is used. A claim is `unmeasured` until a committed
report contains its number and reproduce command. Numbers are copied from the report, not typed
from memory.

> Rule of thumb: if you cannot link the report line, you cannot say the number.

## Claim status (all graduated by 2026-12-24, `v0.1.0`)

| ID | Claim (planned wording) | Milestone | Metric definition | Evidence required | Threshold / target | Status |
|---|---|---|---|---|---|---|
| C-01 | Runs survive worker crash; recovery observed in measured time | M3 | kill epoch → reaper requeue epoch ms | `reports/chaos.md` raw timeline | < 60 s target; actual recorded | measured - worker kill recovery 40.565 s, zombie rejected 40.350 s (< 60 s met); Redis restart reconciled 4 lost jobs once attempt 1 in 26.451 s; DB outage 503/live 200 recovered 0.444 s; duplicate scheduler one cron run; `reports/chaos.md`, `reports/heavy_ci.md` |
| C-02 | API p95 control-plane latency under 30-50 concurrent runs | M3 | HTTP p95 of `GET /runs`, `GET /runs/{id}`, `POST /runs` | `reports/load_test.md` + raw JSON | <= 150-200 ms target; measured value recorded | measured, target partially missed - 0 errors, 30/30 + 50/50 succeeded; GET `/runs` p95 16.26/26.16 ms and GET `/runs/{id}` p95 13.61/23.27 ms met; POST `/runs` p95 469.31/695.40 ms **missed** 150-200 ms target (kept visible); `reports/load_test.md` |
| C-03 | Event history query 100k events under 200 ms | M3 | p95 of `GET /runs/{id}/events?after_seq&limit` and filtered list | `reports/event_query.md` + EXPLAIN | < 200 ms | measured - 5,000 runs / 100,000 events, six scenarios p95 6.9-11.6 ms (< 200 ms met), index plans confirmed; `reports/event_query.md` |
| C-04 | Snapshot/restore speedup vs naive copy on 20k-50k files | M2 | p50/p95 wall time vs copy/tar baselines, same dataset/cache/hardware | `reports/snapshot_benchmark.md` + raw JSON + profile | >= 40-60% target; actual + workloads where it loses | measured — target NOT met: incremental_warm snapshot ~31–35% faster than copy but slower than tar; cold dedup/parallel and all CAS restore paths slower than copy/tar; tar fastest baseline; dedup stored bytes = unique (70.5% less than copy at 70% dupes/50k); full matrix in `reports/snapshot_benchmark.md`, raw `reports/local/bench-matrix/` |
| C-05 | Content-addressed dedup ratio on dataset | M2 | `1 - unique_blobs / files` | benchmark report | dataset property, not perf claim | measured property - dedup stored bytes equal unique content; at 70% duplicate 50k dataset stored bytes are 70.5% less than copy; `reports/snapshot_benchmark.md` |
| C-06 | Two-layer write guard on MCP server (statement validation + mode=ro) | existing `mcp-sql-agent` (prior) | tests asserting rejection | prior repo test output (not this repo) | — | measured elsewhere (link prior repo if used) |
| C-07 | Adversarial matrix: every threat row expected outcome achieved | M4 | expected vs actual per row | `reports/policy_adversarial.md` | 100% rows | measured - 18/18 rows (100%) incl. real `search_policy` prompt injection (M4-T16); evidence `reports/policy_adversarial.md` |
| C-08 | Policy evaluation latency (decision step, no provider call) | M4 | p50/p95 | `reports/policy_adversarial.md` | reported | measured - 500 in-process evaluations, 2 rules, Windows 11/Python 3.12.10: p50 0.0162 ms / p95 0.0200 ms (max 0.0730 ms), <10 ms budget |
| C-09 | Per-run token/cost accounted with pricing version; unknown flagged not zero | M4 | deterministic fake exact; real measured | `reports/model_cost.md` | exact for fake; honest unknown for real | measured (deterministic fake) - pricing `v1`, 8 scenarios: inside budget 60/20 cost 0.100000; 3 pre-check refusals provider calls 0; 2 post overruns cost 0.200000 + `overruns=1` + text withheld; missing/partial usage `tokens_unknown=true` + cost NULL + budget unchanged. Real paid-provider measurement not done (no paid call; HTTP contract via MockTransport) |
| C-10 | Version diff finds ≥1 regression or honest negative on two real RAG versions | M5 | paired per-fixture flags | `reports/version_diff.md` | described, not a numeric promise | measured - diff `3628da47...`: baseline `min_overlap=0.3` vs candidate `0.95` on full 150-question golden set, 150/150 compared, 0 excluded, 44 `outcome_changed` (all answered -> refused; answered 120 -> 76), 30 unanswerable refused both, 0 new/fixed failures, 1 `latency_regression` (q-057 31 -> 97 ms, single sample, no significance claim), cost/token sums null with 150 unknown; ~48.6 s; raw `reports/local/version_diff.json` |
| C-11 | Console e2e green incl. loading/empty/error/partial states + a11y basics | M5 | Playwright pass | `reports/console_e2e.md` | green | measured - 45 Vitest, 22 Playwright e2e passed (incl. 10 axe/keyboard tests, 0 WCAG A/AA violations light/dark), ESLint/`tsc --noEmit` clean, build JS 309.53 kB / 93.67 kB gzip, bundle scan 0 secret/HTML findings; static console service in compose smoke (local + CI) |
| C-12 | Clean start ≤ 10 min from fresh checkout | M6 | timed fresh-env run | `reports/clean_start.md` | <= 10 min | measured (M6-T01) - Windows 11/Docker Desktop, no-cache rebuild 25.7 s + start to all six services healthy 18.7 s + smoke 0.8 s = 45.3 s (<=10 min met; base images warm); cached 23.1 s + 0.8 s; cold base-image pulls not timed |
| C-13 | Compose smoke: health ready + one real run through worker | M1/M6 | command output | `reports/m1-verification.md`, `clean_start.md` | pass | measured in CI (`compose-smoke` job, 2026-12-17; local Docker absent) — see `reports/m1-verification.md` |
| C-14 | Kubernetes manifests: migrate Job + pods ready + smoke run | M6 | kind/k3s apply + run | `reports/k8s_apply.md` | pass | measured (M6-T03/T04) - kind v0.31.0 single node K8s v1.35.0, apply -> steady state 30.6 s, 0 restarts, migrate Job 1/1, smoke exit 0, console proxy 200; k3s untested |
| C-15 | Rollback drill executed; history unchanged; readiness recovers | M6 | before/after query + timestamps | `reports/release_review.md` §1 | pass | measured (M6-T09) - candidate `v0.1.0-rc.2` → previous `v0.1.0-rc.1` ready 7.91 s, ready/console 200, `runs=1, run_events=4, alembic=1` + last run id unchanged, rc.1 smoke ok (`2,8`), rc.2 redeploy 15.27 s history unchanged; BUG-025 CRLF fixed; raw transient queue delay 60 s recorded |
| C-16 | >= 20 meaningful M1 tests; full suite green | M1 | test counts + CI log | `reports/m1-verification.md`, CI | >= 20 meaningful | measured: 80 unit/API + 12 integration passed, ruff clean (local + CI run 50032044745, 2026-12-17) — see `reports/m1-verification.md` |

## Anti-claims (things we explicitly do NOT claim)

| Do not say | Because | Say instead |
|---|---|---|
| "production-ready" / "ready for production" | no HA, single host, load is measured only in a lab setup | "operable on one host with documented limits" |
| "exactly-once execution" | PostgreSQL + Redis gives at-least-once; side effects are workload concerns | "at-least-once with fencing per attempt" |
| "highly available" / "horizontally scalable" | compose single-host; kind single node | "designed for multiple workers; measured at N concurrent runs on one host" |
| "secure sandbox" without qualification | Docker socket is privileged; container isolation has known boundaries | "non-root container with controls A, B, C; socket never exposed" |
| "supports millions of events" | only 100k-event query was measured | "event query measured at 100k rows" |
| "MCP compatible with any server" | one adapter + fixture tested | "tested against the RAG tools and one fixture server" |
| Any % speedup without naming baseline, dataset and cache state | numbers are only meaningful relative to conditions | full sentence with baseline + p50/p95 + conditions |
| "statistically significant improvement" from small fixture N | no justified method yet | "paired counts: X changed, Y newly failed, ..." |

## How a claim gets graduated

1. A report is complete and committed; it contains the metric, environment line, reproduce
   command and raw-data path.
2. Update the row here: status → `measured`, link to the report file and metric name.
3. The README or docs may then state the number with a link to the report.
4. If a later re-run changes the number materially, update the report (re-run) and the row; never
   delete the old report silently.
