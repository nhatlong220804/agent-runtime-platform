# m1-verification

| Field | Value |
|---|---|
| Report | `m1-verification` |
| Milestone | M1 — Durable Run Foundation |
| Status | complete |
| Date | 2026-12-17 |
| Commit | `c2005e9` (full M1 implementation + smoke event check) |
| CI run | https://github.com/nhatlong220804/agent-runtime-platform/actions/runs/50032044745 |
| Environment (unit/API) | Local Windows dev machine, Python 3.12.10, in-memory repository + fake clock + fake queue |
| Environment (integration/compose) | GitHub Actions `ubuntu-latest`, Python 3.12.16, service containers `postgres:16` + `redis:7`; compose stack built from `Dockerfile` (non-root uid 10001) |
| Environment (local compose follow-up) | Same Windows host, Docker Desktop 4.103.0 / Engine 29.10.2 / Compose v5.8.1 (WSL2, cgroup v2, overlayfs), recorded in `reports/m2-environment.md` — see §1a below |
| Known environment constraint | At the M1 gate date Docker was not installed locally, so compose smoke ran in CI first; it was then repeated and passed locally the same day after installing Docker Desktop (see §1a) |
| Reproduce (local) | `.\task.ps1 lint` ; `.\task.ps1 test` (80 tests, no services) |
| Reproduce (CI) | `pytest -m integration` with `DATABASE_URL` + `REDIS_URL` set; `docker compose up -d --build` then `python3 scripts/smoke.py` |

## 1. Measured

| Metric | Value | Unit | Method / definition | Target | Pass? | Notes |
|---|---|---|---|---|---|---|
| Unit + API tests | **80** passed, 0 failed, 0 skipped | tests | `pytest -m "not integration"` (local Windows + CI `lint-test`) | >= 20 meaningful | yes | domain, repository adapter, service, worker, API |
| Lint | **0** errors | ruff findings | `ruff check src tests scripts` (local + CI) | clean | yes | line length 100, E/F/I/UP/B |
| PostgreSQL + Redis integration tests | **12** passed, 0 failed, 0 skipped | tests | `alembic upgrade head` then `pytest -m integration` against `postgres:16` + `redis:7` | green in CI | yes | 8 PostgreSQL repository/service tests + 4 Redis/RQ worker tests |
| Migration from empty database | succeeded | CI step | `alembic upgrade head` on fresh `postgres:16` service container | creates schema + indexes | yes | migration `0001_initial` (runs + run_events + 4 indexes) |
| Compose clean start + readiness | succeeded | CI step | `docker compose up -d --build`; poll `GET /health/ready` until 200 | healthy stack | yes | api, worker, postgres, redis, migrate job |
| Compose smoke: create + replay + worker completion + event order | succeeded | CI step | `scripts/smoke.py`: POST `/runs` → 201; replay same key → 200 same id; poll run → `succeeded`; events ordered, last `run.succeeded` | run reaches `succeeded` through real RQ worker | yes | `compose-smoke` job, 44 s |
| State transitions covered | all legal + illegal pairs | unit tests | `test_domain.py` truth tables | every transition | yes | terminal immutable, `blocked` reserved |
| Idempotency | 201 new / 200 identical replay / 409 conflict | API + integration tests | `test_api.py`, `test_postgres_repository.py::test_concurrent_create_same_key_resolves_to_one_run` | no duplicate run under concurrent create | yes | unique `(agent_name, idempotency_key)` + fingerprint compare |

### 1a. Local compose follow-up (2026-12-17, after installing Docker Desktop)

Docker Desktop 4.103.0 / Engine 29.10.2 / Compose v5.8.1 (WSL2 backend) was installed on the
Windows host after the CI run above. Re-running the same M1 checks locally:

| Check | Result |
|---|---|
| `docker compose up -d --build` | postgres healthy, redis healthy, migrate exited 0, api healthy, worker up |
| `curl http://localhost:8000/health/ready` | `{"status":"ok","checks":{"database":"ok","queue":"ok"}}` |
| `python scripts/smoke.py` | `health ok` → `created + idempotent replay ok` (run `8542a29a-fd0b-4805-bb93-f870624c4146`) → `status: succeeded`, `attempt: 1` → `events ok: ['run.created','run.queued','run.started','run.succeeded']` → `smoke: ok` |
| `POST /runs` idempotency transcript | first `201`, replay `200` (same id), changed body with same key `409` `{"error":{"code":"idempotency_conflict","message":"Idempotency-Key was already used for a different request body"}}` |

Environment details and resource limits: `reports/m2-environment.md`.

### Real persisted event history (sample run, local in-memory replay)

```json
{"seq": 1, "type": "run.created",      "from": null,      "to": "queued",    "attempt": 0}
{"seq": 2, "type": "run.queued",       "from": "queued",  "to": "queued",    "attempt": 0}
{"seq": 3, "type": "run.started",      "from": "queued",  "to": "running",   "attempt": 1}
{"seq": 4, "type": "run.succeeded",    "from": "running", "to": "succeeded", "attempt": 1}
```

Final run: `{"status": "succeeded", "attempt": 1, "output": {"message": "hello", "echo": true, "work_seconds": 0.0}}`.

### Contract implemented (M1)

```text
POST /runs                 201 new | 200 identical replay | 409 idempotency_conflict | 422 validation | 503 queue_unavailable
GET  /runs?status=&agent_name=&limit=&offset=   -> {items, limit, offset, count}
GET  /runs/{uuid}          -> run resource | 404 run_not_found (invalid UUID also 404)
GET  /runs/{uuid}/events?limit=&offset=         -> ordered by seq ascending
POST /runs/{uuid}/cancel   -> queued: cancelled 200 | running: 200 cancel_requested=true | terminal/blocked: 409 invalid_transition
GET  /health/live, /health/ready                -> ready 503 when database or queue is down
```

Lifecycle: `queued -> running -> succeeded | failed | timed_out | cancelled`, plus
`running -> queued` (transient retry with backoff) and `queued -> cancelled`.
`blocked` is defined and rejected from M1 transitions (reserved for M4).

### Test coverage by area (80 unit/API tests)

| Area | File | What it proves |
|---|---|---|
| Domain | `tests/unit/test_domain.py` | legal/illegal transitions, terminal immutability, `blocked` reserved, validation bounds, backoff cap, fingerprint stability |
| In-memory repository | `tests/unit/test_memory_repository.py` | idempotency scope, event seq, stale version guard, bump/extra conditions, heartbeat guard, stale query |
| Service | `tests/unit/test_service.py` | create/replay/conflict, cancel queued/running/terminal, claim/deadline, terminal-once, retry backoff, recovery primitive |
| Worker | `tests/unit/test_worker.py` | success, transient retry then success, exhaustion, permanent error, unexpected error, timeout, cancel during run, stale writer, second worker skipped, heartbeat advance |
| API | `tests/api/test_api.py` | 201/200/409/422/503, list filters/pagination, events order, cancel semantics, health live/ready, worker visibility, no internal fields leaked |

## 2. Worse than expected

1. **First CI integration run failed 11/12 tests** with
   `insert or update on table "run_events" violates foreign key constraint "run_events_run_id_fkey"`.
   Root cause: SQLAlchemy models have no ORM `relationship`, so there is no dependency ordering
   between the `runs` insert and `run_events` insert; PostgreSQL enforces the FK immediately.
   Fix (commit `e0747e3`): `session.flush()` the run row before adding events, and wrap flush +
   commit in the same `IntegrityError` handler. Re-run: 12/12 passed. The in-memory adapter could
   not catch this class of bug, which is exactly why the real PostgreSQL integration job exists.
2. **Docker was unavailable on the local Windows machine at the M1 gate** (as recorded in
   `CONSTRAINTS.md`). The compose stack and smoke test were therefore first verified on the GitHub
   Actions runner. Later the same day Docker Desktop (WSL2) was installed, and the compose stack +
   smoke + 201/200/409 transcript were repeated and passed locally (§1a); environment recorded in
   `reports/m2-environment.md`.
3. **Error body shape has two forms**: domain errors use the envelope
   `{"error": {"code", "message"}}`; schema/validation errors (422) use FastAPI's default
   `{"detail": [...]}`. Design 001 said "validation: FastAPI 422"; this is the observed shape and
   is recorded in the Spec vs reality table.
4. `TestClient` emits a Starlette deprecation warning about `httpx` on this FastAPI version;
   harmless for M1, to revisit when updating test dependencies.

## 3. Decision

- ADR 001 (PostgreSQL authoritative state; Redis/RQ carries run UUIDs only) stands. The
  post-commit enqueue failure path returns 503 while leaving a durable `queued` row; it is covered
  by `test_queue_failure_after_commit_returns_503_but_run_is_durable`.
- Retry path uses the documented backoff `min(base * 2**(attempt-1), cap)`. A timeout is terminal
  (`timed_out`) and is not retried in M1; transient failures retry while attempts remain.
- The M1 stale-run recovery primitive requeues `running` rows whose `heartbeat_at` is older than
  `RUN_STALE_AFTER_SECONDS` (or fails them at the final attempt, or honours a pending cancel). It
  has **no per-attempt fencing token**; M3 replaces it with the reaper + token fencing.
- Heartbeats update `heartbeat_at` without emitting an event per tick (events are transitions /
  milestones; a heartbeat event per second would spam history). This differs from the taxonomy
  listing `run.heartbeat`; recorded in Spec vs reality.
- Cancel on a running run sets `cancel_requested` without bumping `row_version` (guarded by
  status + `cancel_requested=false`), so the worker's in-flight guarded completion still matches.

## 4. Next

1. M2-T01: confirm Docker availability on the machine where M2 integration/benchmark will run;
   record `reports/m2-environment.md` before any benchmark work. (M2 needs a real container runtime.)
2. M2-T02..T05: `SandboxRunner`, isolation controls, exit/timeout/OOM mapping.
3. M2-T06..T12: manifest/blob store, correctness tests, benchmark harness + profile report.
4. Keep the NVIDIA Summer 2027 eligibility question (risk register R-10) resolved before investing
   in later milestones; the project remains valid as a junior backend / AI-platform portfolio.

## 5. Limitations

- `EchoRunner` is inert: it performs no untrusted code, no external side effects, no sandbox.
- No cron/webhook/chat triggers, no SSE, no OTel/Prometheus, no MCP gateway, no console yet (M3-M5).
- Recovery is a primitive without attempt-token fencing; no crash/chaos measurement yet (M3).
- Compose smoke was first executed on CI (Linux runner); repeated locally after Docker Desktop was
  installed later the same day (§1a). Local stack is Docker Desktop WSL2 on Windows 11.
- No load, benchmark, or performance numbers are claimed in M1.
- Migration downgrade exists in `0001_initial.py` but is not exercised by CI in M1.
- The API has no authentication in M1 (single trusted caller); policy/auth arrive with the
  gateway and M6 review.

## 6. Gate checklist (from M1 milestone)

- [x] migration creates schema and indexes from an empty PostgreSQL database — CI `Migrate` step on `postgres:16` (`0001_initial`)
- [x] unit and API suites pass with lint clean — 80 passed, ruff clean (CI `lint-test`)
- [x] PostgreSQL + Redis integration behaviour verified in CI — 12 passed (CI `integration`, real service containers)
- [x] an API-created run finishes through a real worker with ordered persisted events — CI `compose-smoke` (`scripts/smoke.py` asserts status `succeeded` + ordered events ending `run.succeeded`)
- [x] retry, timeout, cancel, idempotency conflict and terminal immutability have tests — see test coverage table; test names in `tests/unit/test_worker.py`, `test_service.py`, `test_api.py`
- [x] compose smoke recorded, or marked `unverified locally` with the exact reason - recorded in CI (`compose-smoke` job) at gate time; local compose smoke + 201/200/409 transcript passed after installing Docker Desktop (§1a)
- [x] report records target misses and the design has `Spec vs reality` filled — this report; `docs/design/001-runtime.md` §Spec vs reality
- [x] README never claims real agents, crash-safety completeness, or production readiness in M1 — README status banner + limitations section state M1 is the durable control plane with the inert EchoRunner
