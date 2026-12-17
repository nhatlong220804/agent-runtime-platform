# Project Status

> Single source of truth for progress. Updated at the end of every session. Status changes only
> with evidence. Last updated: **2026-12-17** (docs phase complete, implementation not started).

## Snapshot

| Item | Value |
|---|---|
| Phase | Documentation complete; M1 implementation **not started** |
| Repository initialized | `git init` done, initial docs commit on `main`; no remote yet |
| Code written | none (17+ design/working docs only) |
| Tests | none |
| Reports complete | 0 of 14 planned |
| Milestone gates passed | 0 of 6 |
| Next action | M1-T01: repo skeleton + fix design status line; then M1-T02 domain |

## Milestones

| Milestone | Design | Tasks done | Gate | Report | Notes |
|---|---|---|---|---|---|
| M1 Foundation | accepted (design complete) | 0 / 21 | 0 / 8 | not started | ready to start; Docker not required for M1 correctness tests |
| M2 Sandbox + workspace | draft (design complete) | 0 / 14 | 0 / 9 | not started | blocked by M1; environment check is first task (Docker required) |
| M3 Triggers + observability + recovery | draft (design complete) | 0 / 17 | 0 / 8 | not started | blocked by M1/M2 |
| M4 MCP gateway + policy + budgets | draft (design complete) | 0 / 17 | 0 / 7 | not started | blocked by M3 |
| M5 Version diff + console | draft (design complete) | 0 / 13 | 0 / 8 | not started | blocked by M4 |
| M6 Delivery + operations | draft (design complete) | 0 / 13 | 0 / 10 | not started | blocked by M5 |

## Current focus

| Field | Value |
|---|---|
| Task | none in progress (awaiting go-ahead to start M1) |
| Blocked by | none for M1; Docker status unknown for M2 (`reports/m2-environment.md` not written) |
| Decisions open | none blocking M1 |
| Environment | Windows dev machine; Docker unavailable at M1 time per CONSTRAINTS.md; Python 3.12 |

## Next three actions

1. M1-T01 — create package skeleton, pyproject, ruff/pytest config, `task.ps1`; correct design
   status line so docs do not claim implementation.
2. M1-T02..T05 — domain statuses/transitions, typed Run validation, retry/timeout with injectable
   clock, fingerprint; tests beside each.
3. M1-T06..T09 — SQLAlchemy models, Alembic migration, repository, in-memory adapter, PostgreSQL
   integration tests.

## Evidence counters (proof inventory)

| Proof | Artifact | Status |
|---|---|---|
| API + state transitions | `reports/m1-verification.md` | not started |
| Real PostgreSQL/Redis integration | CI integration log | not started |
| Snapshot speedup + profile | `reports/snapshot_benchmark.md` | not started |
| Sandbox security | `reports/sandbox_security.md` | not started |
| Load + recovery | `reports/load_test.md`, `reports/chaos.md` | not started |
| Event query | `reports/event_query.md` | not started |
| Policy + approval safety | `reports/policy_adversarial.md` | not started |
| Cost accounting | `reports/model_cost.md` | not started |
| Version comparison | `reports/version_diff.md` | not started |
| Console e2e | `reports/console_e2e.md` | not started |
| Clean start + verification + release review | `reports/clean_start.md`, `reports/final_verification.md`, `reports/release_review.md` | not started |

## Session log (append-only)

| Date | What happened | Evidence | Next |
|---|---|---|---|
| 2026-12-17 | ROADMAP + charter + constraints + milestones M1-M6 written | docs/ROADMAP.md, docs/… | M1 design |
| 2026-12-17 | Full design docs 001-006, ADRs 001-010 (001 accepted, 002-010 proposed), working docs (status, task board, workflow, risks, claims, environment matrix, review rubric, interview prep, templates) written; no code | `git log` | M1-T01 |
