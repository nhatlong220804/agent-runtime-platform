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

## Current self-score (2026-12-17, M1 complete; M2-T01..T06 done)

| D1 | D2 | D3 | D4 | D5 | D6 | D7 | D8 | D9 | D10 |
|---|---|---|---|---|---|---|---|---|---|
| 3 | 3 | 3 | 3 | 3 | 1 | 1 | 1 | 3 | 3 |

M1 gives evidence for guarded concurrency, idempotency, real PostgreSQL/Redis integration and
compose smoke; M2-T03/T04/T06 give evidence for sandbox isolation, bounded output and manifest
safety. D6 (observability) waits for M3; D7 (performance measurement) waits for the M2 benchmark
report; D8 (operations) waits for M6. Scores move only with evidence in `reports/`.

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
