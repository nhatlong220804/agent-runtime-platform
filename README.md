# Agent Runtime Platform

A shared platform for running AI agents reliably: package an agent once, run it from an API, a
cron schedule or a webhook, each run in its own isolated environment, with durable state, crash
recovery, governed tool calls (MCP), budgets, observability and a version diff with a small web
console.

Built as a portfolio project targeting the **NVIDIA Software Engineer Intern, AI Agent Platform
(Summer 2027)** job description, and as a junior backend / AI-platform work sample.

> **Status (2026-12-17): M1 complete and verified; M2 in progress (M2-T01..T06: environment,
> sandbox contract + Docker runner, isolation controls, bounded output, SIGTERM→grace→SIGKILL,
> workspace manifest v1); blob store and M3–M6 not started.**
> This repository currently contains the durable run foundation (M1): idempotent run creation
> through a FastAPI control plane, PostgreSQL state, Redis/RQ dispatch and a deterministic worker
> with an inert `EchoRunner`. Evidence: 80 unit/API tests, 12 PostgreSQL + Redis integration
> tests, and a Docker Compose smoke run, all green in
> [CI run 50032044745](https://github.com/nhatlong220804/agent-runtime-platform/actions/runs/50032044745)
> — see [`reports/m1-verification.md`](reports/m1-verification.md). There is **no sandbox, no
> real agent, no scheduler, no SSE/console yet**, and nothing here is production-ready.
> Docker Desktop (WSL2) is installed on the dev machine: local Compose + smoke passed after the CI
> run, and the environment is recorded in
> [`reports/m2-environment.md`](reports/m2-environment.md). Truthful progress board:
> [`docs/STATUS.md`](docs/STATUS.md).

## Why this project

Running an agent reliably is a platform problem, not a prompt problem: the same packaged agent
must run on a schedule, on demand or from chat; every run must be isolated; state must survive a
worker crash; tool calls must be governed; one version must be comparable with another. This is
the problem described in the target JD ("AI agents are moving from demos to daily engineering
work, and running them reliably and safely at scale is a hard systems problem").

It also maps directly to the JD's intern projects:

| JD intern project | Milestone | Deliverable |
|---|---|---|
| Speed up how agents save and restore their working files (profile, benchmark on tens of thousands of files) | M2 | Content-addressed workspace snapshot/restore + measured benchmark vs copy/tar; profiling evidence |
| Compare runs of two agent versions (outcomes, duration, cost, regressions) — API + console view | M5 | Diff job + paired fixture comparison + React/TypeScript console |
| Run status view (blocked / failed / healthy) with activity log — API + tests | M3 + M5 | Event stream + SSE + run timeline in console |

## What M1 implements

| Capability | Where | Verified by |
|---|---|---|
| Run lifecycle state machine (`queued → running → succeeded / failed / timed_out / cancelled`, transient retry back to `queued`; `blocked` reserved for M4) with `InvalidTransition` on illegal moves and immutable terminal states | `src/agent_platform/domain/` | `tests/unit/test_domain.py` |
| Idempotent create: `Idempotency-Key` 8–128 chars scoped by `agent_name`, canonical SHA-256 request fingerprint → 201 new / 200 identical replay (never re-enqueued) / 409 conflict | `service/runs.py`, `db/repository.py`, `api/app.py` | `tests/unit/test_service.py`, `tests/api/test_api.py`, `tests/integration/test_postgres_repository.py` |
| PostgreSQL 16 schema via SQLAlchemy 2 + Alembic (`runs`, `run_events`, unique constraints, indexes); guarded updates on `status` + `row_version` + optional conditions; stale writes affect zero rows | `db/`, `migrations/` | `tests/integration/test_postgres_repository.py`, `tests/unit/test_memory_repository.py` |
| FastAPI API: `POST /runs`, `GET /runs` (status/agent filters, pagination), `GET /runs/{id}`, `GET /runs/{id}/events` (ordered by `seq`), `POST /runs/{id}/cancel`, `GET /health/live`, `GET /health/ready` (503 if DB or queue down) | `src/agent_platform/api/` | `tests/api/test_api.py` |
| Redis 7 + RQ dispatch adapter (run UUIDs only; PostgreSQL stays authoritative); queue failure after commit returns 503 `queue_unavailable` while leaving a durable `queued` run | `service/queue.py`, `worker/jobs.py` | `tests/api/test_api.py`, `tests/integration/test_redis_rq.py` |
| Worker: claim, heartbeat, deadline/timeout, cancellation checks, deterministic backoff retry, exhaustion → terminal failure once, `EchoRunner` (inert input only) | `src/agent_platform/worker/` | `tests/unit/test_worker.py`, `tests/integration/test_redis_rq.py` |
| Stale-running recovery primitive (requeue with backoff, fail after final attempt, honour pending cancel) — **no attempt-token fencing yet** (M3) | `service/runs.py`, `worker/__main__.py` | `tests/unit/test_service.py`, `tests/integration/test_postgres_repository.py` |
| Packaging: Dockerfile (non-root uid 10001), Compose stack (`postgres:16-alpine`, `redis:7-alpine`, migrate job, api, worker), `scripts/smoke.py`, `task.ps1`, GitHub Actions CI (`lint-test`, `integration`, `compose-smoke`) | `Dockerfile`, `docker-compose.yml`, `.github/workflows/ci.yml` | CI run 50032044745 |

### M1 API at a glance

```text
POST /runs                      headers: Idempotency-Key: 8..128 chars
  body: {"agent_name":"echo","agent_version":"0.1.0","input":{"message":"hello"},"timeout_seconds":30,"max_attempts":3}
  201 new | 200 identical replay | 409 idempotency_conflict | 422 validation | 503 queue_unavailable
GET  /runs?status=&agent_name=&limit=20&offset=0   -> {items, limit, offset, count}
GET  /runs/{uuid}                                   -> run resource or 404 run_not_found
GET  /runs/{uuid}/events?limit=20&offset=0          -> ordered by seq ascending
POST /runs/{uuid}/cancel                            -> queued: cancelled | running: cancel_requested=true | terminal: 409
GET  /health/live                                   -> {"status":"ok"}
GET  /health/ready                                  -> dependency status; 503 when not ready
```

`EchoRunner` input: `message` (required, ≤ 2000 chars), optional `work_seconds` (0–30) and
`fail_times` (0–10) to exercise timeout/retry behaviour deterministically. Domain errors use
`{"error": {"code", "message"}}`; FastAPI request-validation 422s use its default `{"detail": [...]}`.

## Quick start

Prerequisites: Python 3.12 (local tests need no database, Redis or Docker). On Windows use
`.\task.ps1 <task>` (no `make` required); the same commands work cross-platform with the module
invocations shown in parentheses.

```powershell
# 1. Local setup + verification (in-memory adapters, no services)
.\task.ps1 setup          # creates .venv and installs the package with dev extras
.\task.ps1 lint           # ruff check src tests scripts          (python -m ruff check ...)
.\task.ps1 test           # 80 unit/API tests, 12 integration deselected (pytest -m "not integration")

# 2. Full stack (requires Docker with Compose v2)
docker compose up -d --build
curl http://localhost:8000/health/ready
python scripts/smoke.py   # POST run -> replay -> wait for worker -> assert succeeded + ordered events

# 3. Integration tests against real services (as CI does)
#    DATABASE_URL=postgresql+psycopg://...  REDIS_URL=redis://...
alembic upgrade head
pytest -m integration     # 12 tests: PostgreSQL repository/races + Redis/RQ worker flow
```

Environment variables are documented in [`.env.example`](.env.example) (database/redis URLs, page
sizes, default timeout/attempts, retry base/cap, stale threshold, input max bytes, worker id,
runner). Local tests use `FakeClock`, a fake queue and an in-memory repository lock. Docker Desktop
4.103.0 (WSL2, Engine 29.10.2, Compose v5.8.1) is installed on the author's Windows 11 machine;
`docker compose up -d --build` + `python scripts/smoke.py` passed both in CI and locally. Compose
publishes only port 8000 (API); PostgreSQL/Redis are internal to the compose network. Host and
container limits: [`reports/m2-environment.md`](reports/m2-environment.md).

## Architecture (target)

```text
Client/API/Webhook/Cron/Chat
            │
      Control Plane — FastAPI + PostgreSQL + Redis queue
      (runs, events, agent_versions, tools, artifacts, approvals)
            │
      Worker + Scheduler + Reaper
      queued → running → blocked → failed / succeeded / cancelled
      retry/backoff · idempotency · cancel · timeout · crash recovery (attempt-token fencing)
            │
      Sandbox Runner — Docker container per run
      non-root · resource limits · read-only rootfs · temp workspace · network none · egress policy (M4)
            │
      Workspace Store — content-addressed
      snapshot/restore: manifest + dedup + parallel streaming + packing (measured)
            │
      Agent + MCP Tool Gateway + Model Gateway
      schema validation · allowlist · approval gate · timeout · token/cost budget · audit log
            │
      Observability — OpenTelemetry trace per attempt · Prometheus metrics · JSON logs · SSE
            │
      React/TypeScript Console — run status · activity log · version diff · regressions
```

Shipped so far: the control plane (FastAPI + PostgreSQL), Redis/RQ dispatch, the worker with the
inert `EchoRunner`, and the recovery primitive. Everything from the Sandbox Runner down is
designed but not built yet (M2–M6).

Key decisions (see ADRs): PostgreSQL is the authoritative run state and Redis/RQ only carries run
ids; every attempt will be fenced by an attempt token (M3); a content-addressed workspace store
backs snapshot/restore; every tool call goes through one gateway with deterministic, deny-by-default
policy and attempt-bound one-time approvals; the console is a static read-only client.

## Milestones

| Milestone | Objective | Status |
|---|---|---|
| [M1 Foundation](docs/milestones/M1-foundation.md) | Durable, idempotent runs through API → PostgreSQL → Redis → worker | **complete** — gate passed, [`reports/m1-verification.md`](reports/m1-verification.md) |
| [M2 Sandbox + workspace](docs/milestones/M2-sandbox-workspace.md) | Isolated per-run execution + measured content-addressed snapshot/restore | **in progress** — M2-T01..T06 done: environment, `SandboxRunner` + Docker runner + worker mapping, isolation controls, bounded output, SIGTERM→grace→SIGKILL, manifest v1 ([`reports/sandbox_security.md`](reports/sandbox_security.md)); blob store and benchmark next |
| [M3 Triggers + observability + recovery](docs/milestones/M3-scheduler-observability-recovery.md) | Cron/webhook/chat triggers, event stream, traces/metrics, crash recovery | not started |
| [M4 MCP gateway + policy + budgets](docs/milestones/M4-mcp-gateway-policy.md) | Governed MCP tools, approvals, token/cost budgets, audit | not started |
| [M5 Version diff + console](docs/milestones/M5-version-diff-console.md) | Paired version comparison API + React/TypeScript console | not started |
| [M6 Delivery + operations](docs/milestones/M6-production-delivery.md) | Reproducible deploy, SLO, runbook, rollback drill, release evidence | not started |

## Documentation

Full map: [`docs/README.md`](docs/README.md).

| Start with | What it gives you |
|---|---|
| [`ROADMAP.md`](ROADMAP.md) | Strategy, architecture, milestones, targets |
| [`docs/PROJECT_CHARTER.md`](docs/PROJECT_CHARTER.md) | Problem, goals, non-goals, measurable completion bar |
| [`docs/NVIDIA_ENGINEERING_BAR.md`](docs/NVIDIA_ENGINEERING_BAR.md) + [`docs/REVIEW_RUBRIC.md`](docs/REVIEW_RUBRIC.md) | JD-to-proof matrix, intern-plus-one rule, reviewer scoring rubric |
| [`docs/CONSTRAINTS.md`](docs/CONSTRAINTS.md) | Binding engineering defaults and local-environment reality |
| [`docs/STATUS.md`](docs/STATUS.md) + [`docs/TASK_BOARD.md`](docs/TASK_BOARD.md) | Truthful progress + every task M1-T01 … M6-T13 |
| [`docs/WORKFLOW.md`](docs/WORKFLOW.md) | Session loop, commit/PR rules, definition of ready/done, when to stop and ask |
| Designs [`001`](docs/design/001-runtime.md) … [`006`](docs/design/006-production-delivery.md) | Spec-first contracts, data models, failure modes, Spec vs reality |
| ADRs [`docs/adr/`](docs/adr/) | Decisions with alternatives, consequences, revisit triggers |
| [`docs/RISK_REGISTER.md`](docs/RISK_REGISTER.md), [`CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md), [`ENVIRONMENT_MATRIX.md`](docs/ENVIRONMENT_MATRIX.md) | What can go wrong; which number may be claimed; what is verified where |
| [`docs/INTERVIEW_PREP.md`](docs/INTERVIEW_PREP.md) | Interview prompts with answer outlines per milestone |
| [`reports/README.md`](reports/README.md) | Evidence index — `m1-verification.md` and `m2-environment.md` complete, others `not started` |

## Repository layout

```text
README.md                 this file
ROADMAP.md                strategy, architecture, milestones, targets
CHANGELOG.md
docs/                     charter, constraints, designs, ADRs, milestones, working docs, templates
  design/                 000 template + 001-runtime … 006-production-delivery
  adr/                    000 template + 001 (accepted) … 010 (proposed)
  milestones/             M1-foundation … M6-production-delivery
reports/                  evidence index + m1-verification.md, m2-environment.md (measured); other reports placeholders
src/agent_platform/       M1 control plane
  domain/                 status machine, errors, clock, retry math, fingerprint, models
  db/                     SQLAlchemy models, PostgreSQL repository, in-memory adapter
  service/                RunService lifecycle + RQ queue adapter
  api/                    FastAPI app factory + schemas
  worker/                 Worker lifecycle, EchoRunner, RQ job entrypoint + worker module
migrations/               Alembic env + 0001_initial (runs, run_events)
tests/                    unit/, api/, integration/ (marker: integration)
scripts/smoke.py          compose smoke check (health, create, replay, worker completion, events)
Dockerfile                python:3.12-slim, non-root uid 10001
docker-compose.yml        postgres:16-alpine + redis:7-alpine + migrate + api + worker
alembic.ini, pyproject.toml, task.ps1, .env.example
.github/                  PR template + ci.yml (lint-test, integration, compose-smoke)
```

## How evidence works here

- Every milestone has an acceptance gate, a test matrix, a report with measured numbers, and a
  "NVIDIA reviewer lens" section describing what would be rejected.
- A number may appear in README/a CV/interview only after it is in a committed report
  ([`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md)). Until then it is `unmeasured`.
- Design docs and ADRs carry a **Spec vs reality** section filled after implementation; history is
  not rewritten to look tidy.
- Status changes only with evidence ([`docs/WORKFLOW.md`](docs/WORKFLOW.md) §Definition of Done).

## Known limitations (current)

- **`EchoRunner` is inert.** It echoes input and can simulate work/failures; it runs no LLM, no
  untrusted code and has no sandbox (M2).
- **No attempt-token fencing yet.** Completion is guarded by `status`, `row_version` and `attempt`;
  stale-running recovery is a requeue/fail primitive with no crash/chaos measurement yet (M3).
- **No scheduler, webhook/chat triggers, SSE, OpenTelemetry/Prometheus, MCP gateway, budgets,
  version diff or console** (M3–M5).
- **No API authentication** in M1 — it assumes a single trusted caller; policy/auth arrive with
  the gateway and M6 review.
- **Queue failure after commit** returns 503 `queue_unavailable` and leaves a durable `queued` run;
  there is no automatic outbox reconciliation yet.
- **Sandbox is mid-M2** — `DockerSandboxRunner` runs a per-attempt container with isolation
  controls (uid 10001, cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs `/work`, network
  none, pids/mem/cpu/wall limits), bounded stdout/stderr capture with truncation flags,
  SIGTERM→grace→SIGKILL timeout, and maps exit/timeout/OOM/image-missing; workspace manifest v1
  is implemented, but the content-addressed blob store, snapshot/restore benchmark and
  `RUNNER=sandbox` wiring are not done yet (M2-T07..T13).
- Explicitly **not** claimed: production readiness, high availability, exactly-once execution, or
  performance beyond what a report measured. Remaining limitations will be tracked in
  `reports/release_review.md`.

## License

MIT — see [LICENSE](LICENSE).
