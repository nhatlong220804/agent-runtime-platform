# Project Status

> Single source of truth for progress. Updated at the end of every session. Status changes only
> with evidence. Last updated: **2026-12-17** (M1 complete and verified).

## Snapshot

| Item | Value |
|---|---|
| Phase | M1 **complete** (gate passed); M2–M6 not started |
| Repository | Public GitHub repo `nhatlong220804/agent-runtime-platform`, branch `main`, CI green |
| Code written | M1 run foundation: domain, SQLAlchemy/Alembic persistence, in-memory adapter, service, FastAPI API, Redis/RQ queue adapter, worker + `EchoRunner`, Dockerfile, compose stack, smoke script |
| Tests | 80 unit/API tests (local + CI), 12 PostgreSQL/Redis integration tests (CI), compose smoke (CI) |
| Reports complete | 1 of 15 planned (`reports/m1-verification.md`) |
| Milestone gates passed | 1 of 6 (M1) |
| Next action | M2-T01: record Docker/CPU/RAM/disk environment in `reports/m2-environment.md` before any benchmark work (Docker is unavailable on the local Windows machine) |

## Milestones

| Milestone | Design | Tasks done | Gate | Report | Notes |
|---|---|---|---|---|---|
| M1 Foundation | implemented and verified | 21 / 21 | 8 / 8 passed | complete — `reports/m1-verification.md` | CI run 50032044745: `lint-test`, `integration`, `compose-smoke` all green |
| M2 Sandbox + workspace | draft (design complete) | 0 / 14 | 0 / 9 | not started | first task is environment check; needs a Docker daemon (not on local Windows machine; CI runner or another host) |
| M3 Triggers + observability + recovery | draft (design complete) | 0 / 17 | 0 / 8 | not started | blocked by M2 |
| M4 MCP gateway + policy + budgets | draft (design complete) | 0 / 17 | 0 / 7 | not started | blocked by M3 |
| M5 Version diff + console | draft (design complete) | 0 / 13 | 0 / 8 | not started | blocked by M4 |
| M6 Delivery + operations | draft (design complete) | 0 / 13 | 0 / 10 | not started | blocked by M5 |

## Current focus

| Field | Value |
|---|---|
| Task | M1 closed; nothing in progress |
| Blocked by | M2 needs a Docker daemon. Local Windows machine has none; options: run M2 integration/benchmarks in an environment with Docker, or install Docker Desktop/WSL2 first. |
| Decisions open | none blocking M2 design; ADRs 002–010 remain proposed |
| Environment | Windows dev machine (Python 3.12.10), no local Docker/PostgreSQL/Redis; GitHub Actions `ubuntu-latest` has Docker + service containers |

## Next three actions

1. M2-T01 — record the real Docker/CPU/RAM/disk environment in `reports/m2-environment.md`
   (or record that Docker is still unavailable and choose a host before writing sandbox code).
2. M2-T02..T05 — `SandboxRunner` protocol, container isolation controls asserted via
   `docker inspect`, bounded stdout/stderr, SIGTERM → grace → SIGKILL path.
3. M2-T06..T08 — manifest v1 schema, content-addressed blob store, correctness property tests.

## Evidence counters (proof inventory)

| Proof | Artifact | Status |
|---|---|---|
| API + state transitions | `reports/m1-verification.md` | complete |
| Real PostgreSQL/Redis integration | CI `integration` job (run 50032044745) | complete |
| Compose clean start + smoke | CI `compose-smoke` job (run 50032044745) | complete (CI only; no local Docker) |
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
| 2026-12-17 | M1-T01..T21 implemented: domain, persistence, service, API, RQ worker, Dockerfile, compose, CI, smoke; 80 unit/API + 12 integration tests; CI fix for `run_events` FK flush (`e0747e3`); compose-smoke job added (`cd6b4bc`); smoke asserts ordered events (`c2005e9`). CI run 50032044745 green on all 3 jobs. Report + status docs updated. | `reports/m1-verification.md`, `git log c2005e9` | M2-T01 |
