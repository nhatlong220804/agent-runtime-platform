# Review Rubric

How changes and milestones are reviewed in this repository. It is also the self-review sheet
before every milestone gate: score honestly from artifacts only, fix the lowest dimension first.

This rubric extends [`ENGINEERING_BAR.md`](ENGINEERING_BAR.md) with an explicit scale and
rejection reasons.

## Scale (0–4)

| Score | Meaning |
|---|---|
| 0 | absent or contradicted by evidence |
| 1 | stated intent only (docs) with no implementation or test |
| 2 | works on the happy path; some tests; gaps visible |
| 3 | correct on normal, boundary and failure cases; measured; docs match reality |
| 4 | 3 + a reviewer can rerun, find the trade-off and the limitation, and defend it without the author |

A milestone gate requires **every dimension >= 2**, and core dimensions (D1, D3, D4, D9) >= 3.

## Dimensions

| ID | Dimension | What a reviewer looks for | What loses points |
|---|---|---|---|
| D1 | Problem framing & scope discipline | problem stated in one paragraph; non-goals explicit; later ideas recorded not coded | scope creep; a feature with no metric; buzzword architecture |
| D2 | Design & contracts | exact interfaces/data contracts; options with rejected alternatives; failure table; spec-vs-reality | hand-wavy boxes; no failure modes; "we will handle errors" |
| D3 | Correctness & concurrency | single-writer transitions; guarded updates; idempotency definition; fencing; tests for races | read-modify-write; "unique constraint solves it"; no stale-writer test |
| D4 | Testing | failure cases beside happy paths; no sleeps; real-service integration; CI gates meaningful | only happy paths; SQLite as concurrency proof; skipped tests counted as pass; flaky tests |
| D5 | Security & trust boundaries | sandbox boundary honest; least privilege; policy fail-closed; untrusted output never drives policy; secret handling | Docker socket presented as safe; prompt-only policy; secrets in logs/bundle |
| D6 | Observability | structured events as source of truth; traces correlated across queue; low-cardinality metrics; useful audit | logs as event history; run_id labels in Prometheus; unreadable dump |
| D7 | Performance measurement | baseline named; hardware/cache recorded; profile justifies optimisation; where it loses reported | timings without environment; intuition-driven optimisation; mixing machines |
| D8 | Operations & delivery | runbook commands exercised; rollback drilled; clean start timed; SLO from measured values | rollback written but never run; aspirational SLO numbers; "works on my machine" |
| D9 | Docs & claims honesty | README claims link to reports; Spec-vs-reality filled; limitations prominent, no `production-ready` | a number with no report; omitted known failure; docs drift from behavior |
| D10 | Ownership & communication | small commits, PR descriptions with measured/what-broke/next; clean code | one giant commit; ignoring failing tests; unexplained shortcuts |

## Final self-score (2026-12-24, M1-M6 complete; `v0.1.0` released)

| D1 | D2 | D3 | D4 | D5 | D6 | D7 | D8 | D9 | D10 |
|---|---|---|---|---|---|---|---|---|---|
| 3 | 3 | 4 | 3 | 3 | 3 | 3 | 3 | 4 | 3 |

Evidence by dimension (from committed artifacts only):

- **D1 (3):** product goals, non-goals and milestone sequence in `PROJECT_CHARTER.md`;
  scope held to the six milestones (no M7 or unscoped feature added).
- **D2 (3):** designs 001-006, ADRs 001-010, exact API/data contracts, failure tables and
  `Spec vs reality` sections (`reports/release_review.md` §3).
- **D3 (4):** PostgreSQL-authoritative state, guarded `UPDATE ... WHERE status/row_version/
  attempt_token`, idempotency key + canonical fingerprint, fencing and stale-writer tests on
  real PG16 (`tests/integration/test_postgres_repository.py`, `test_zombie_postgres.py`).
- **D4 (3):** 654 non-integration (649 passed, 5 Windows skips; CI Linux passes all), 86
  integration, 45 Vitest + 22 Playwright; CI gates G1-G5 green, nightly/release green;
  known limits: compose smoke uses inert `EchoRunner`, no paid-provider integration.
- **D5 (3):** threat model 28/28 final (24 mitigated, 4 accepted with reasons), fail-closed
  policy, one-time approvals, sandbox non-root/no-network/read-only rootfs, secret-free
  images; accepted risks stay explicit (no API auth, dev-grade K8s DB Secret).
- **D6 (3):** structured run_events + SSE, OTel span tree with traceparent through queue,
  low-cardinality Prometheus metrics, JSON logs with redaction and sanitised audit
  (`reports/m3-observability.md`).
- **D7 (3):** reproducible profiling (cProfile/py-spy) and full 20k-50k benchmark matrix with
  named baselines; target speedup **not met** and reported honestly
  (`reports/snapshot_benchmark.md`); load/chaos measured with misses visible.
- **D8 (3):** clean start 45.3 s, runbook sections exercised, rollback drill ready 7.91 s /
  redeploy 15.27 s with history unchanged, K8s kind apply 30.6/51.9 s, release workflow
  run `51583902850` published `v0.1.0` with verified checksums (`reports/final_verification.md`).
- **D9 (4):** README links every number to a report; 15/15 gate reports complete; known gaps
  and accepted risks prominent; no production-ready or speedup claim; stale working-doc
  statuses corrected on 2026-12-24.
- **D10 (3):** small committed slices, bug log, threat/design review, demo and release notes;
  solo repository, so no external reviewer evidence yet.

All core dimensions (D3, D4, D9, and the M6 gate core D8/D9/D5) are >= 3. Scores move only with
evidence in `reports/`; post-release risks remain listed in `reports/final_verification.md`.

## Gate expectations by milestone

| Milestone | Must reach >= 3 | Must reach >= 2 | Hard rejection examples |
|---|---|---|---|
| M1 | D2, D3, D4, D9 | D1, D6, D10 | happy-path-only tests; idempotency not tested; 500s for expected errors; unverified claimed as passed |
| M2 | D3, D5, D7, D4 | D2, D6, D9 | benchmark not fair (cache/hardware mix); Docker socket called safe; path traversal untested; speed claim without profile |
| M3 | D3, D6, D7, D4 | D1, D2, D9 | exactly-once claim; stale timestamp-only recovery; flat counters as only observability; recovery with no timings |
| M4 | D5, D3, D4, D9 | D2, D6, D10 | policy bypass via prompt; approval reusable across attempts; unknown cost as zero; injection test is a toy |
| M5 | D4, D9, D10 | D1, D2, D3, D5 | average-only diff; missing run as zero-cost success; p-value from tiny N; console holds secrets; e2e flaky |
| M6 | D8, D9, D5 | all others | rollback not exercised; "production-ready"; SLO aspirational; clean start hidden manual step; threat accepted without reason |

## Recurring review questions (the short list)

1. Where is the authoritative run state when Redis restarts?
2. What happens when two clients submit the same idempotency key concurrently?
3. Can a timeout and a cancellation race produce two terminal events?
4. What evidence proves a retry did not execute a non-idempotent side effect twice?
5. How does an operator distinguish queued, blocked, timed-out and permanently failed work?
6. What happens to logs and audit records when the worker dies?
7. Can the console bypass policy or reach the database directly?
8. Which benchmark baseline was used, and was the cache cold or warm?
9. Where are rejected design alternatives recorded?
10. Which planned property remains unverified or unmeasured?

## Self-review procedure

1. Before any gate, score all 10 dimensions from artifacts only (no memory).
2. Write one line beside each dimension: evidence path or "none".
3. Fix anything < 2 and any core dimension < 3 before requesting review.
4. In the milestone report's "Worse than expected" section, name the dimension that improved
   least and why.
5. Never adjust the rubric to fit the result; adjust the work.
