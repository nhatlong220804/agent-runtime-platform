# Agent Runtime Platform

[![ci](https://github.com/nhatlong220804/agent-runtime-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/nhatlong220804/agent-runtime-platform/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.12%2B-3776AB)
![license](https://img.shields.io/badge/license-MIT-green)

Durable, sandboxed runtime for AI agents: an idempotent run API, PostgreSQL state, Redis/RQ
dispatch, a Docker sandbox with isolation controls, a deterministic workspace manifest, and — on
the roadmap — tool governance, observability, version diffing and a small web console.

> Status: **M1 complete; M2 complete — gate passed (2026-12-20); M3 complete — gate passed 8/8
> (2026-12-20); M4 in progress (M4-T01..T05 complete).** M2 delivers the sandbox runner + isolation controls, bounded output,
> SIGTERM→grace→SIGKILL, workspace manifest v1, content-addressed blob store + fail-closed
> restore, fixtures, optimisation candidates + profile-driven path fix, full 20k–50k benchmark
> report, and `RUNNER=sandbox` worker/API wiring with workspace restore before / snapshot after
> (manifest ref in the run output). M3-T01 adds the trigger identity migration
> (`runs.trigger_key` partial unique index, `runs.schedule_id` FK, `schedules` table) verified
> with upgrade/downgrade + unique-constraint tests on PostgreSQL 16; M3-T02 adds the PostgreSQL
> advisory-lock scheduler loop (cron slot math, deterministic trigger key, one run per slot,
> overdue no-burst, worker role flag); M3-T03 makes cron slot math DST-aware (fall-back repeated
> hour = two runs, spring-forward skipped hour = zero runs + warning) and logs missed-slot
> warnings; M3-T04 adds the signed webhook trigger (`POST /webhooks/{source}`, HMAC-SHA256,
> ±300 s skew, constant-time compare, delivery-id/body-hash dedupe, 201/200/401/404/409);
> M3-T05 adds `/schedules` CRUD (cron/timezone/input validation, next_run_at recompute) and
> `POST /runs?trigger_type=chat` with an agent-scoped hashed trigger key; M3-T06 adds cursor
> event history (`after_seq`) and the SSE stream (replay from `Last-Event-ID`, 300 ms poll,
> `: ping` heartbeat, closes on terminal); M3-T07 adds lease columns, token-minting claim and
> token-guarded heartbeat/completion (5 s heartbeat / 30 s TTL); M3-T08 adds the lease-expiry
> reaper (backoff/fail/cancel branches, guarded no-double-recovery); M3-T09 logs
> `stale_worker_rejected` for zombie attempts with no terminal event (two-worker PG test);
> M3-T10 adds the OTel span tree (`run.create` → `queue.enqueue` → `worker.claim` →
> `sandbox.execute` → `worker.complete`), `traceparent` through RQ job metadata and `runs.trace_id`;
> M3-T11 adds low-cardinality Prometheus metrics, `/metrics` and request-latency middleware
> (forbidden `run_id`/`attempt` labels, bounded line count); M3-T12 adds redacted JSON logs and
> scripted event-taxonomy checks, with `reports/m3-observability.md` complete; M3-T13 adds the
> load harness + 30/50 concurrent `reports/load_test.md` (0 errors; GET p95 met; POST p95 missed
> target) and fixes an SSE terminal-drain race (BUG-017); M3-T14 adds 100k-event seed/query
> benchmarks + EXPLAIN plans (`reports/event_query.md`: all p95 6.9–11.6 ms < 200 ms met, index
> scans confirmed); M3-T15 adds the chaos worker-kill/zombie harness, short-TTL RetryScheduler
> lock failover and delayed-retry ceiling fix (BUG-018/019); M3-T16 adds Redis restart
> reconciliation (`Reconciler`, 5 s tick / 30 s age) and the resilience chaos harness (Redis
> crash restart reconciled all 4 lost jobs once in 26.451 s, duplicate scheduler one cron run
> +200.7 ms, DB outage readiness 503/200 recovery 0.444 s, poison failed at attempt 2), completing
> `reports/chaos.md` (worker-kill recovery 40.565 s, zombie 40.350 s, both < 60 s target; zombie
> immunity asserted). M3-T17 accepts ADR 004/005/007, fills Spec vs reality with the recorded
> limitations and passes the M3 gate 8/8. M4-T01 locks the deterministic 10-stage policy order,
> reason codes, approval states/transitions, tool-call statuses and run-budget fields in
> `policy/enums.py` with unit tests; M4-T02 adds migration `0005_m4_registry` for `mcp_servers`,
> `tool_definitions` and `policy_rules` (upgrade/downgrade clean, unique tool version, policy
> effect check). M4-T03 adds the MCP registry API (`POST/GET /mcp/servers`, discover, health ping,
> `GET /tools`) with JSON-schema capture, canonical schema hash, idempotent discovery and health
> states; M4-T04 adds the `ToolAdapter` protocol, deterministic `FakeToolAdapter` and real
> `StdioMcpAdapter` on pinned `mcp==2.4.0` (verified against a real MCP stdio fixture server);
> M4-T05 adds the `POST /tool-calls` gateway path with migration `0006_m4_tool_calls`
> (`tool_calls`/`audit_events`), argument schema/size validation, ownership/replay fencing,
> allow/default-deny policy, basic envelope and audit persistence. M4 is in progress; M5–M6
> are not done yet.
> Every number below is measured and links to the report that produced it; see
> [`docs/STATUS.md`](docs/STATUS.md) for the live progress board.

**Reviewer fast path:**
[Architecture](docs/architecture.md) ·
[Design notes (Vietnamese)](docs/design_notes.md) ·
[Case study](docs/case_study.md) ·
[Design docs](docs/design/001-runtime.md) ·
[ADRs](docs/adr) ·
[Reports index](reports/README.md) ·
[Bug log](docs/bug_log.md) ·
[Runbook](docs/RUNBOOK.md) ·
[Changelog](CHANGELOG.md)

## What this demonstrates

- **Durable run control plane, not a notebook**: FastAPI + PostgreSQL 16 + Redis 7/RQ, with a
  state machine (`queued → running → succeeded / failed / timed_out / cancelled`, transient retry
  back to `queued`) and guarded updates on `(status, row_version)`.
- **Idempotency defined, not assumed**: `Idempotency-Key` scoped by `agent_name` plus a canonical
  SHA-256 request fingerprint over agent name/version, input, timeout and attempts; 201 new, 200
  identical replay without re-enqueue, 409 conflict; a concurrent-create test runs on real
  PostgreSQL.
- **A real sandbox boundary**: one Docker container per attempt as uid 10001 with `--cap-drop ALL`,
  `no-new-privileges`, read-only rootfs, tmpfs `/work`, network `none`, pids/memory/CPU/wall
  limits, no bind mounts and never the Docker socket — asserted from live `docker inspect`.
- **Outcome mapping with one terminal writer**: exit 0 → `succeeded`; non-zero → failed
  `sandbox_exit_nonzero`; timeout → `timed_out`; OOM → failed `sandbox_oom`; missing image → failed
  `sandbox_image_missing`; daemon outage → transient retry. The worker keeps the single-terminal
  invariant.
- **Bounded output and timeouts**: stdout/stderr are drained and capped at `output_bytes` with
  stored refs and truncation flags; wall-clock expiry sends SIGTERM, waits a grace period, then
  SIGKILLs a trap-ignoring container.
- **Spec-first evidence**: design docs, 10 ADRs with rejected alternatives, per-milestone plans,
  a claims register that blocks unmeasured numbers, and reports that record what was worse than
  expected and what remains unverified.
- **Honest limitations**: the full 20k–50k snapshot benchmark/profile, triggers,
  observability, MCP gateway and console are still roadmap work; a 1,500-file T09
  pilot shows cold CAS is slower than copy/tar; nothing here is production-ready.

## Results at a glance

Measured on a Windows 11 host (Docker Desktop 4.103.0 / Engine 29.10.2, WSL2, cgroup v2) and on
GitHub Actions `ubuntu-latest` unless noted. Details: [`reports/m1-verification.md`](reports/m1-verification.md),
[`reports/m2-environment.md`](reports/m2-environment.md), [`reports/sandbox_security.md`](reports/sandbox_security.md).

| Area | Measured | Evidence |
|---|---|---|
| M1 unit + API tests | **80 passed** (0 failed, 0 skipped); `ruff check` clean | [`reports/m1-verification.md`](reports/m1-verification.md) |
| M1 PostgreSQL + Redis integration | **12 passed** against `postgres:16` + `redis:7` service containers | CI `integration` job; [`reports/m1-verification.md`](reports/m1-verification.md) |
| M1 compose smoke | migrate → `/health/ready` → create 201 → replay 200 → real RQ worker completes → ordered events ending `run.succeeded` | CI `compose-smoke` + local run in [`reports/m1-verification.md`](reports/m1-verification.md) §1a |
| M2 sandbox Docker integration | **17 passed** (fact mapping, `docker inspect` isolation controls, bounded output, SIGTERM/grace/SIGKILL) | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| M2 workspace manifest v1 | **34 passed**, 1 skipped locally (Windows symlink permission; CI Linux runs it); canonical JSON determinism, path/symlink rules, schema rejection | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| M2 workspace blob store + restore | **21 new tests** (content addressing, atomic writes, concurrent put, byte-equivalent roundtrip, corrupt/missing blob fail-closed, unsafe manifest/destination rejection) | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| M2 restore fixture/property suite | **23 cases** (20 passed, 3 skipped locally on Windows-only skips; duplicated content, empty files/dirs, Unicode/spaces/long names, 5 MiB file, seeded random trees, symlink escape, traversal/absolute entries, stale attempt guard, failure cleanup, concurrent snapshot/restore) | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| M2-T09 optimisation candidates + pilot | 1,500 files / 30% dupes / 3 reps, all restores verified byte-equivalent: cold `dedup_seq` 1,999/5,541 ms and `dedup_parallel` 988/3,412 ms (snapshot/restore p50) slower than `copy` 710/656 ms and `tar` 126/428 ms; `incremental_warm` snapshot 437 ms beats copy but not tar — **no speedup claim yet**, full 20k–50k matrix pending | [`reports/snapshot_benchmark.md`](reports/snapshot_benchmark.md) |
| M2-T11 profiling | cProfile + py-spy (20k files / 30% dupes, Linux container): found pathlib/repeated-mkdir hotspots; after fix cProfile snapshot 3.79→1.84 s (2.06x), restore 3.42→1.69 s (2.03x); hashing 4.2%/9.4%; packing excluded from profile evidence | [`reports/snapshot_benchmark.md`](reports/snapshot_benchmark.md) |
| M2 sandbox runner + workspace integration (M2-T13) | **21 Docker integration tests** (controls, mapping, bounded output, signals, workspace restore/snapshot + escaping-symlink rejection); `RUNNER=sandbox` worker/API wiring; M1 PG/Redis lifecycle suite runs under `RUNNER=sandbox` in CI | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| Non-integration test suite | **209 collected** (204 passed, 5 skipped locally for Windows symlink/POSIX-mode checks; CI Linux runs them) | `pytest -m "not integration"` |
| Snapshot/restore benchmark (full matrix) | 20k/50k × dupes 0/30/70%, 5 reps, Linux container: `tar` fastest baseline; `incremental_warm` snapshot ~31–35% faster than copy but slower than tar; cold CAS/restore and parallel threads slower; dedup stored bytes = unique (70.5% less than copy at 70% dupes/50k); >=40–60% target **not met** — no speedup claim | [`reports/snapshot_benchmark.md`](reports/snapshot_benchmark.md) |

## Architecture

```mermaid
flowchart LR
  Client[API client] --> API[FastAPI control plane]
  API --> PG[(PostgreSQL 16<br/>runs + run_events)]
  API --> Q[[Redis 7 + RQ<br/>run ids only]]
  Q --> Worker[Worker<br/>claim · heartbeat · retry]
  Worker --> PG
  Worker --> Sandbox[Docker sandbox<br/>one container per attempt]
  Sandbox --> Store[(Store<br/>bounded output refs · manifest v1)]
  subgraph planned [Designed, not built yet]
    Triggers[Triggers<br/>cron · webhook · chat]
    Obs[Observability<br/>OTel · Prometheus · JSON logs]
    GW[MCP tool gateway<br/>policy · approvals · budgets]
    Console[React console<br/>run view · version diff]
  end
  Triggers -.-> API
  API -.-> Obs
  Worker -.-> GW
  Console -.-> API
```

Solid boxes are implemented and tested today; dashed boxes are designed in
[`docs/design/`](docs/design) and tracked in [`ROADMAP.md`](ROADMAP.md). More detail:
[`docs/architecture.md`](docs/architecture.md).

Key decisions (see [ADRs](docs/adr)): PostgreSQL is the authoritative run state and Redis/RQ only
carries run ids; every transition is a guarded update so a stale writer affects zero rows; the
sandbox returns facts and only the worker writes terminal state; Docker socket access is a
privileged boundary held only by the worker.

## Quickstart

Prerequisites: Python 3.12. Local unit/API tests need no database, Redis or Docker.

```powershell
# 1. Local setup + unit/API verification (no services required)
.\task.ps1 setup          # creates .venv and installs the package with dev extras
.\task.ps1 lint           # ruff check src tests scripts
.\task.ps1 test           # 209 non-integration tests

# 2. Full stack (Docker + Compose v2)
docker compose up -d --build
curl.exe http://localhost:8000/health/ready   # Linux/macOS: curl ...
.\task.ps1 smoke          # create -> replay -> real worker -> succeeded + ordered events

# 3. Integration tests against real PostgreSQL 16 + Redis 7 (CI wires service containers)
#    Point DATABASE_URL / REDIS_URL at local services (the compose file keeps DB/Redis internal).
.\.venv\Scripts\Activate.ps1
alembic upgrade head
pytest -m integration     # PostgreSQL/Redis + Docker sandbox tests
```

Create a run against the running stack (scan `scripts/smoke.py` for the full replay/poll flow):

```bash
curl -s http://localhost:8000/runs \
  -H "content-type: application/json" \
  -H "Idempotency-Key: readme-example-0001" \
  -d '{"agent_name":"echo","agent_version":"0.1.0","input":{"message":"hello"}}'
```

On Linux/macOS use `make setup`, `make lint`, `make test`, `make test-integration`, `make smoke`
(or the equivalent `python -m ...` commands); activate `.venv/bin/activate` before calling
`alembic`, `pytest` or `python scripts/smoke.py` directly. Environment variables are documented in
[`.env.example`](.env.example) (database/Redis URLs, page sizes, timeout/attempt defaults, retry
base/cap, stale threshold, input max bytes, worker id, runner, `STORE_DIR`). Compose publishes only
port 8000; PostgreSQL and Redis are internal to the compose network. Host and container limits:
[`reports/m2-environment.md`](reports/m2-environment.md).

The test sandbox suites need a running Docker daemon and the `python:3.12-slim` image (pulled if
missing). Compatibility: Python 3.12+, Linux/Windows with Docker, PostgreSQL 16, Redis 7.

## API

| Endpoint | Purpose |
|---|---|
| `POST /runs` | Create a run; requires `Idempotency-Key` (8–128 chars). 201 new / 200 identical replay / 409 `idempotency_conflict` / 422 validation / 503 `queue_unavailable` |
| `GET /runs?status=&agent_name=&limit=&offset=` | Filtered, newest-first list `{items, limit, offset, count}` |
| `GET /runs/{uuid}` | Run resource or 404 `run_not_found` |
| `GET /runs/{uuid}/events?limit=&offset=` | Event history ordered by `seq` ascending |
| `POST /runs/{uuid}/cancel` | Queued → `cancelled`; running → `cancel_requested=true`; terminal → 409 `invalid_transition` |
| `GET /health/live` | `{"status":"ok"}` |
| `GET /health/ready` | Database + queue status; 503 when not ready |

Domain errors use `{"error": {"code", "message"}}`; FastAPI request-validation 422s use its
default `{"detail": [...]}`. The inert `EchoRunner` takes `message` (required, ≤ 2000 chars) and
optional `work_seconds` (0–30) / `fail_times` (0–10); sandbox runs take `image` and `command`.
Request/response contracts, failure modes and the Spec vs reality table live in
[`docs/design/001-runtime.md`](docs/design/001-runtime.md) and
[`docs/design/002-sandbox-workspace.md`](docs/design/002-sandbox-workspace.md).

## Verification and evidence

```powershell
.\task.ps1 lint                  # ruff
.\task.ps1 test                  # unit + API (in-memory repository, fake clock/queue)
.\task.ps1 test-integration      # needs DATABASE_URL, REDIS_URL, Docker daemon
.\task.ps1 smoke                 # needs a running compose stack
```

CI (`.github/workflows/ci.yml`) runs three jobs on every push: `lint-test` (ruff + 209
non-integration tests), `integration` (`alembic upgrade head` + 29 tests against PostgreSQL 16 and
Redis 7 service containers, including the Docker sandbox suites) and `compose-smoke` (build the
stack, wait for readiness, run `scripts/smoke.py`). Reports follow a fixed structure — Measured /
Worse than expected / Decision / Next — and [`reports/README.md`](reports/README.md) is the index.
Numbers may only appear in the README after they are in a committed report
([`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md)).

## Design docs and ADRs

This repository is written spec-first; implementation is measured against the spec and the
differences are recorded in each design's **Spec vs reality** section.

- Designs: [001 runtime](docs/design/001-runtime.md) · [002 sandbox + workspace](docs/design/002-sandbox-workspace.md) ·
  [003 triggers/observability/recovery](docs/design/003-scheduler-observability-recovery.md) ·
  [004 MCP gateway/policy](docs/design/004-mcp-gateway-policy.md) ·
  [005 version diff + console](docs/design/005-version-diff-console.md) ·
  [006 delivery](docs/design/006-production-delivery.md).
- ADRs: [001 foundation stack](docs/adr/001-foundation-stack.md),
  [002 content-addressed workspace](docs/adr/002-content-addressed-workspace.md),
  [003 sandbox isolation](docs/adr/003-sandbox-isolation.md),
  [004 trigger identity/schedule](docs/adr/004-trigger-identity-and-schedule.md),
  [005 recovery fencing](docs/adr/005-recovery-fencing.md) and
  [007 observability](docs/adr/007-observability-standard.md) are accepted;
  [006 policy/approval](docs/adr/006-policy-and-approval.md) and 008–010 remain proposed.
- Supporting docs: [architecture](docs/architecture.md) · [design notes (Vietnamese, English technical terms)](docs/design_notes.md) · [case study](docs/case_study.md) ·
  [bug log](docs/bug_log.md) · [project charter](docs/PROJECT_CHARTER.md) ·
  [engineering bar](docs/ENGINEERING_BAR.md) · [review rubric](docs/REVIEW_RUBRIC.md) ·
  [test strategy](docs/TEST_STRATEGY.md) · [threat model](docs/THREAT_MODEL.md) ·
  [security baseline](docs/SECURITY_BASELINE.md) · [runbook](docs/RUNBOOK.md) ·
  [SLO](docs/SLO.md) · [glossary](docs/GLOSSARY.md) · [docs map](docs/README.md).
- Per-milestone work logs: [M1](docs/sessions/M1.md) · [M2](docs/sessions/M2.md) ·
  [M3](docs/sessions/M3.md) · [M4](docs/sessions/M4.md) · [M5](docs/sessions/M5.md) ·
  [M6](docs/sessions/M6.md).

## Repository map

```text
src/agent_platform/
  domain/       state machine, errors, clock, retry math, fingerprint, models
  db/           SQLAlchemy models, PostgreSQL repository, in-memory adapter
  service/      RunService, schedules, queue adapter, retry scheduler, reaper, reconciler
  api/          FastAPI app factory + run/schedule/webhook/event/metrics/MCP-registry routers
  worker/       Worker lifecycle, EchoRunner, SandboxTaskRunner adapter, RQ job entrypoint
  sandbox/      contracts (Limits/SandboxSpec/SandboxResult), Docker runner, bounded output store
  workspace/    manifest v1, content-addressed blob store, snapshot + fail-closed restore
  scheduler/    POSIX cron parser (DST-aware), advisory-lock scheduler loop
  observability/ OTel tracing wrapper, bounded Prometheus metrics, redacted JSON logs
  policy/       M4 policy effects, reason codes, 10-stage order table, approval/budget enums
  mcp/          M4 registry service, schema capture/hash, adapters (ToolAdapter, FakeToolAdapter,
                StdioMcpAdapter), API router
migrations/     Alembic env + 0001_initial .. 0005_m4_registry
tests/          unit/, api/, integration/ (real PostgreSQL, Redis/RQ, Docker sandbox, MCP stdio)
scripts/        smoke.py, load_test.py, seed_events.py, bench_event_query.py, chaos_worker.py,
                chaos_resilience.py, workspace benchmark/profile scripts
docs/           designs, ADRs, milestones, working docs, threat model, runbook
reports/        measured reports + evidence index (8/15 complete; M4 reports not started)
```

## Limitations and next steps

- **M3 is complete — gate passed 8/8 (M3-T01..T17).** M2 closed with the Docker sandbox, deterministic
  workspace manifest v1, CAS store + fail-closed restore and `RUNNER=sandbox` wiring; the
  benchmark report records tar as the fastest baseline, incremental warm snapshot ~31–35%
  faster than copy but slower than tar, cold CAS/restore + parallel threads slower, and the
  >=40–60% target not met, so **no speedup is claimed** (CAS kept for integrity/dedup/manifest).
  M3-T01 adds the trigger identity migration (`runs.trigger_key` partial unique index,
  `runs.schedule_id`, `schedules` table); M3-T02 adds the PostgreSQL advisory-lock scheduler
  loop that creates exactly one cron run per due slot with a deterministic trigger key and no
  catch-up burst; M3-T03 adds DST-aware slot math (fall-back repeated hour = two runs,
  spring-forward skipped hour = zero runs + warning) and missed-slot warning logs; M3-T04 adds
  the signed webhook trigger (`POST /webhooks/{source}`, HMAC-SHA256 over `timestamp.raw_body`,
  ±300 s skew, constant-time compare, delivery-id/body-hash dedupe, 201/200/401/404/409);
  M3-T05 adds `/schedules` CRUD (cron/timezone/input validation, `next_run_at` recompute,
  enable/disable) and `POST /runs?trigger_type=chat` with an agent-scoped hashed trigger key;
  M3-T06 adds cursor event history (`after_seq`) and SSE replay/poll/heartbeat/close with
  reconnect no-skip/no-duplicate tests; M3-T07 adds lease columns (`attempt_token`, `lease_owner`,
  `lease_expires_at`), token-minting claim, token-guarded heartbeat (5 s) and terminal/retry/
  cancel writes (30 s TTL, stale attempts affect 0 rows); M3-T08 adds the lease-expiry reaper
  (requeue with exponential backoff, fail `lease_expired`, cancel-requested case, guarded so
  racing reapers/completion/late heartbeats cannot double-recover); M3-T09 logs
  `stale_worker_rejected` when a zombie attempt finishes after losing its token, with no
  terminal event (two-worker PG integration test); M3-T10 adds OTel tracing (`run.create` →
  `queue.enqueue` → `worker.claim` → `sandbox.execute` → `worker.complete` span tree, traceparent
  in RQ job metadata, `runs.trace_id`); M3-T11 adds low-cardinality Prometheus metrics with
  `/metrics`, request-latency middleware, runtime gauges from DB and forbidden-label/line-bound
  tests (API process scrape; worker counters wired via injection); M3-T12 adds JSON logs with
  redaction (required fields + secret/PII redaction), structured events and scripted event
  taxonomy checks; `reports/m3-observability.md` is complete; M3-T13 adds `scripts/load_test.py`
  and `reports/load_test.md` (30/50 concurrent: 0 HTTP errors, 30/30 + 50/50 succeeded, GET p95
  13.6-26.2 ms met, POST p95 469/695 ms missed target, single worker queue wait/e2e recorded) plus
  an SSE terminal-drain fix (BUG-017). M3-T14 adds `scripts/seed_events.py` +
  `scripts/bench_event_query.py` and `reports/event_query.md` (100,000 events / 5,000 runs, six
  HTTP scenarios p95 6.9–11.6 ms < 200 ms met, EXPLAIN uses `ix_run_events_run_seq` and
  `ix_runs_status_lease_expires`, no index migration). M3-T15 adds `scripts/chaos_worker.py`
  (compose worker kill + zombie freeze with raw timelines), per-worker `RetryScheduler`
  short-TTL lock failover (BUG-018) and `ceil_schedule_time` delayed-retry scheduling (BUG-019);
  `reports/chaos.md` records worker-kill recovery 40.565 s and zombie recovery 40.350 s (both
  < 60 s target, zombie immunity asserted). M3-T16 adds `service/reconciler.py`
  (queued runs older than 30 s with no queue/scheduled job re-enqueued on a 5 s tick; started jobs
  ignored) and `scripts/chaos_resilience.py` (`redis_restart`, `duplicate_scheduler`, `db_outage`,
  `poison`): Redis crash restart lost 4 queue jobs but all 4 runs succeeded attempt 1 after one
  reconciliation in 26.451 s; two scheduler-enabled workers produced one cron run (+200.7 ms); DB
  outage readiness returned 503 `database=error` while `/health/live` stayed 200 and recovered in
  0.444 s with a new run succeeding; poison `max_attempts=2` failed `lease_expired` on attempt 2
  with no attempt 3. M3-T17 accepts ADR 004/005/007, fills Spec vs reality with the recorded
  honest limitations and passes the M3 gate 8/8; 8/15 reports are complete (`reports/load_test.md`,
  `reports/event_query.md`, `reports/chaos.md` plus earlier milestones) and M5–M6 are not done
  yet. M4 is in progress: M4-T01 locks policy order, reason codes, approval states/transitions,
  tool-call statuses and run-budget fields in `policy/enums.py` (6 unit tests). M4-T02 adds
  registry/policy tables (`mcp_servers`, `tool_definitions`, `policy_rules`) with ORM rows and
  2 PostgreSQL migration tests (unique tool version, policy effect check, clean downgrade). M4-T03
  adds `mcp/registry.py` + `mcp/schema.py` + `api/mcp.py`: `POST/GET /mcp/servers`,
  `POST /mcp/servers/{id}/discover`, `POST /mcp/servers/{id}/health`, `GET /tools?server=&name=`
  with captured input/output schemas, canonical schema hash, idempotent repeat discovery,
  409 conflict, 422 malformed schema and 502 unavailable-server health updates (10 new tests).
  M4-T04 adds `mcp/adapters/` (`ToolAdapter`, deterministic `FakeToolAdapter`, real
  `StdioMcpAdapter` using pinned `mcp==2.4.0`), default app wiring and a real MCP SDK stdio
  fixture integration test (ping, discovery schemas, `search_policy`/`query_sql` calls). M4-T05
  adds `mcp/gateway.py` + `api/tool_calls.py` + migration `0006_m4_tool_calls`:
  `POST /tool-calls` resolves registered tools/versions, validates arguments (schema + 16 KiB cap),
  enforces running-run/attempt-token ownership and step replay uniqueness, evaluates policy
  (priority, deny beats allow, default deny), invokes through the adapter, returns a basic
  envelope and persists sanitized `tool_calls`/`audit_events` rows; every failure path has a
  reason code and test (3 arg + 3 policy + 8 API + 2 PG tests).
- **`EchoRunner` is inert** — it echoes input and simulates work/failures; real workloads run in
  the Docker sandbox runner.
- **Chaos is measured on the compose stack (M3-T15+T16).** Worker kill, zombie freeze, Redis
  crash restart reconciliation, duplicate scheduler, DB outage readiness and poison attempt limit
  are documented in `reports/chaos.md`. Reconciliation runs on a 5 s tick with a 30 s queued-age
  threshold; readiness can take ~4 s to report a failed dependency because the check waits on its
  connection attempt. Chaos harnesses are separate from CI correctness tests.
- **M4 is in progress (M4-T01..T05).** The policy enums/order table, registry/policy migration
  `0005_m4_registry`, registry API, adapters (`ToolAdapter`, `FakeToolAdapter`, `StdioMcpAdapter`
  on `mcp==2.4.0`) and first gateway call path (`POST /tool-calls` + migration
  `0006_m4_tool_calls` for `tool_calls`/`audit_events`, argument validation, ownership/replay,
  allow/default-deny policy, basic envelope and audit persistence) are in place. Result caps/
  redaction, full policy truth table/fail-closed, approvals/resume and model budgets are next
  (M4-T06..T17). Version diff and console (M5), M6 operations hardening and API authentication are
  not built yet — the control plane assumes a single trusted caller.
- **Queue failure after commit** returns 503 `queue_unavailable` and leaves a durable `queued`
  run. Redis restart reconciliation re-enqueues queued runs with no queue/scheduled job after
  `RECONCILE_AGE_SECONDS` (30 s default); before that threshold a lost job stays queued.
- Explicitly **not** claimed: production readiness, high availability, exactly-once execution, or
  performance beyond what a committed report measured.

## Contributing

Local setup, test layers, commit style and review expectations are in
[`CONTRIBUTING.md`](CONTRIBUTING.md). Security reports and the current trust model are in
[`SECURITY.md`](SECURITY.md).

## License

MIT — see [LICENSE](LICENSE).
