# M1 — Durable Run Foundation

| Field | Value |
|---|---|
| Status | complete — 21/21 tasks, 8/8 gates passed with evidence (2026-12-17) |
| Milestone | M1 of 6 |
| Objective | Create and execute durable, idempotent agent runs through API → PostgreSQL → Redis → worker |
| Dependencies | none; docs complete 2026-12-17 |
| Design | [001-runtime.md](../design/001-runtime.md) |
| ADR | [001-foundation-stack.md](../adr/001-foundation-stack.md) |
| Reports | [`reports/m1-verification.md`](../../reports/m1-verification.md) (complete) |
| Effort | 5-8 focused sessions; slice order is fixed |

## 1. Why this slice, and where it sits in the JD

JD line: *"Backend fundamentals: REST APIs, a relational database such as PostgreSQL, and
concurrency."* Intern project C: *"a run status view that shows which agent runs are blocked,
failed or healthy, … backed by an API and automated tests."* M1 is the durable data model and
lifecycle everything else reads from.

Queueing a string and printing `done` proves nothing about an agent platform. The foundation is
a durable lifecycle: repeated submission does not duplicate work, a worker can recover state,
retry follows explicit policy, cancellation is visible, and run history survives processes.

Every milestone must contain all four layers of the "intern-plus-one" bar in
`NVIDIA_ENGINEERING_BAR.md`: core behaviour, correctness tests, operations, and measurement.

## 2. Scope

**In scope**

- FastAPI app factory, typed run/query/error contracts, env configuration.
- PostgreSQL `runs` and `run_events` tables with Alembic migration and useful indexes.
- SQLAlchemy 2 repository with guarded transitions; deterministic in-memory adapter for unit tests.
- Redis/RQ adapter and standalone worker entry point (job payload = run UUID only).
- Lifecycle `queued → running → succeeded | failed | timed_out | cancelled`; `blocked` and
  `cancel_requested` defined but not reachable in M1.
- Idempotency by agent + key + request fingerprint, timeout, bounded attempts, exponential retry,
  cooperative cancellation, per-run event history, and a stale-run recovery primitive.
- `EchoRunner`: inert deterministic runner with `message`, bounded `work_seconds`, `fail_times`.
- Unit/API tests (>= 20), PostgreSQL/Redis integration test paths, CI workflow.
- Dockerfile + Compose for api, worker, postgres, redis; non-root; healthchecks.
- `reports/m1-verification.md` with measured and unverified items.

**Out of scope (and why)**

- Real agent execution, Docker sandbox, file snapshots — M2.
- Cron/webhook/chat triggers, SSE, recovery fencing — M3.
- MCP, policy, budgets, model calls — M4.
- OpenTelemetry/Prometheus — M3.
- Console, Kubernetes, version registry — M5/M6.
- Any claim of crash-safety completeness or production readiness.

## 3. Deliverables

| Deliverable | Path | Done when |
|---|---|---|
| Package skeleton | `pyproject.toml`, `src/agent_platform/`, `tests/`, `.env.example`, `task.ps1` | `pip install -e ".[dev]"` works; lint + pytest entrypoints exist |
| Domain module | `src/agent_platform/domain/` | statuses, transitions, errors, retry/timeout/clock with tests |
| Persistence | `src/agent_platform/db/` + `alembic/versions/` | migration applies on empty PostgreSQL 16; repository tests |
| Service layer | `src/agent_platform/service/` | create/replay, guarded cancel, pagination, queue-failure path |
| API | `src/agent_platform/api/` | every endpoint in the contract; error mapping; health live/ready |
| Worker + queue adapter | `src/agent_platform/worker/`, `queue/` | job runs through real Redis/RQ; claim/heartbeat/timeout/retry/cancel |
| Container + compose | `Dockerfile`, `docker-compose.yml` | non-root; api/worker/postgres/redis; healthchecks; compose smoke or documented unverified |
| CI | `.github/workflows/ci.yml` | lint, unit/API, integration (postgres+redis services) jobs green |
| Evidence report | `reports/m1-verification.md` | every gate row has evidence or an explicit `unverified` entry |
| Design update | `docs/design/001-runtime.md` §Spec vs reality | filled with observed differences |

## 4. Task breakdown

Each task is one commit-sized change with tests. `TASK_BOARD.md` mirrors this list with statuses.

| ID | Slice | Task | Done when |
|---|---|---|---|
| M1-T01 | S0 Setup | Repo skeleton, pyproject, ruff, pytest config, env names, `task.ps1`; fix design status line | empty test run passes; `ruff check` clean |
| M1-T02 | S1 Domain | Status enum + transition table + `InvalidTransition` | every legal/illegal pair covered by tests |
| M1-T03 | S1 Domain | Typed `Run`/`RunInput` validation: bounds from CONSTRAINTS (timeout 1-3600, attempts 1-10, input <= 16 KiB, message <= 2000) | boundary tests at both ends of each range |
| M1-T04 | S1 Domain | Retry delay `min(base*2**(attempt-1), cap)` and deadline math with injectable UTC clock | deterministic delay tests; no wall-clock sleeps |
| M1-T05 | S1 Domain | Canonical request fingerprint (sorted JSON of agent name/version/input/timeout/max_attempts) | same input → same hash; key order/whitespace independent |
| M1-T06 | S2 Persistence | SQLAlchemy models `runs`, `run_events`, indexes, Alembic migration | upgrade/downgrade on empty PG; `alembic upgrade head` in CI |
| M1-T07 | S2 Persistence | Repository: transaction-scoped create (+ `created`/`queued` events), guarded claim/update, append event, list/get/events pagination | stale `row_version` update affects 0 rows |
| M1-T08 | S2 Persistence | In-memory repository adapter with lock for race tests | same contract suite runs against both adapters |
| M1-T09 | S2 Persistence | PostgreSQL integration tests: constraints, concurrent duplicate create, stale writer | tests run against real service in CI |
| M1-T10 | S3 Service | Create/replay: 201 new, 200 identical replay, 409 same key/different body, 422 validation | idempotency replay never re-enqueues |
| M1-T11 | S3 Service | Cancel: queued → cancelled with no worker run; running → flag → cooperative cancel; terminal → 409 `invalid_transition` | race test cancel vs completion has one terminal event |
| M1-T12 | S3 Service | Query: filters (`status`, `agent_name`), stable newest-first order, bounded pagination, events ordered by `seq`, 404 unknown id | pagination boundary tests (limit 1, max 100, offset past end) |
| M1-T13 | S4 API | FastAPI app factory, routes, error envelope, dependency wiring, `/health/live`, `/health/ready` | contract tests for each status code; ready false when db/queue down |
| M1-T14 | S5 Runtime | Env config, RQ adapter (enqueue by run UUID), worker entrypoint, enqueue-after-commit failure path | queue down → 503 `queue_unavailable`, run stays durable `queued` |
| M1-T15 | S4 Worker | Claim guard, heartbeat, execute `EchoRunner`, deadline check, cancel checks, error mapping | success/transient/permanent/timeout/cancel tests |
| M1-T16 | S4 Worker | Retry schedule with backoff, attempt exhaustion, terminal-once guard, events for retry | duplicate completion attempt affects 0 rows |
| M1-T17 | S4 Worker | Worker/API unit + race tests incl. competing claimers, second terminal writer | full suite >= 20 meaningful tests |
| M1-T18 | S5 Runtime | `Dockerfile` (non-root, multi-stage) + `docker-compose.yml` (api, worker, postgres, redis) + healthchecks | compose config valid; service starts without root |
| M1-T19 | S6 Verification | CI workflow: lint/type + unit/API job; integration job with PostgreSQL 16 + Redis 7 services | CI green on PR; logs accessible |
| M1-T20 | S6 Verification | Compose smoke: health ready + one API run completes through worker; if Docker absent, record exact reason | smoke recorded or `unverified locally` with reason |
| M1-T21 | S6 Verification | `reports/m1-verification.md`; fill `Spec vs reality`; README section for M1 (no over-claim) | every gate row has evidence or explicit gap |

## 5. Contract summary (see design for full detail)

```text
POST /runs  (Idempotency-Key 8..128)
  201 new | 200 identical replay | 409 idempotency_conflict | 422 validation | 503 queue_unavailable
GET  /runs?status=&agent_name=&limit=&offset=      -> {items, limit, offset, count}
GET  /runs/{uuid}                                   -> run resource | 404 run_not_found
GET  /runs/{uuid}/events?limit=&offset=             -> {items, limit, offset, count}
POST /runs/{uuid}/cancel                            -> cancelled / 409 invalid_transition
GET  /health/live                                   -> {"status":"ok"}
GET  /health/ready                                  -> dependencies status; 503 when not ready
```

`Run` fields: `id, agent_name, agent_version, trigger_type(api), input, request_hash,
idempotency_key, status, attempt, max_attempts, timeout_seconds, available_at, started_at,
finished_at, heartbeat_at, deadline_at, row_version, output, error_code, error_message,
created_at, updated_at`. `RunEvent`: `id, run_id, seq, type, from_status, to_status, attempt,
code, message, details, created_at`, unique `(run_id, seq)`.

## 6. Test matrix (target: >= 20 meaningful tests)

| Area | Cases |
|---|---|
| Domain | every legal and illegal transition; attempt limits; timeout deadline; deterministic retry delays; fingerprint canonicalisation |
| Create | new 201; identical replay 200; conflicting input 409; missing/too-short key 422; changed agent; input size boundary |
| Worker | success; transient retry with backoff; permanent failure; exhaustion; timeout meaning; cancel queued; cancel running race |
| Race safety | stale claim/update rejected; second terminal update rejected; idempotency race on real PostgreSQL |
| Query | filters; stable order; limits/offsets; unknown ID; events ordered |
| Health | live always ok; ready distinguishes DB and queue outage |
| Integration | real PostgreSQL + Redis: job executes, events persisted in order, duplicate enqueue behaviour documented |

## 7. Acceptance gate

- [x] migration creates schema and indexes from an empty PostgreSQL database — CI `Migrate` step (`alembic upgrade head`, migration `0001_initial`)
- [x] unit and API suites pass with lint clean — 80 passed, `ruff check` clean (local + CI `lint-test`)
- [x] PostgreSQL + Redis integration behaviour verified in CI — 12 passed (CI `integration`, `postgres:16` + `redis:7` service containers)
- [x] an API-created run finishes through a real worker with ordered persisted events — CI `compose-smoke` (`scripts/smoke.py`: 201 → replay 200 → `succeeded` → ordered events ending `run.succeeded`)
- [x] retry, timeout, cancel, idempotency conflict and terminal immutability have tests — see `reports/m1-verification.md` test coverage table
- [x] compose smoke recorded, or marked `unverified locally` with the exact reason - recorded in CI `compose-smoke` at gate time; repeated and passed locally after Docker Desktop install (`reports/m1-verification.md` §1a)
- [x] report records target misses and the design has `Spec vs reality` filled — `reports/m1-verification.md`, `docs/design/001-runtime.md`
- [x] README never claims real agents, crash-safety completeness, or production readiness in M1 — README status/limitations state M1 is the control plane with the inert `EchoRunner`

## 8. Evidence to publish (contents of `reports/m1-verification.md`)

Report header (commit, date, environment, reproduce commands) then: one architecture sequence
diagram for create and worker completion; API transcript showing idempotent 201 vs 200 and 409;
test output summary with counts; database/queue integration commands and result; a state diagram
plus a real event-history sample; known limitations (fake runner, no sandbox, no scheduler/SSE,
recovery not load-tested); four required sections — Measured / Worse than expected / Decision /
Next.

## 9. NVIDIA reviewer lens

| They will check | Passing looks like | What fails review |
|---|---|---|
| Single writer per transition | `UPDATE … WHERE status=… AND row_version=…`; zero rows on stale write; test proves it | read-modify-write with no guard; status set from log text |
| Idempotency definition | fingerprint covers agent + input + timeout + attempts; key scoped, replay proven by test | "if key in dict" in memory; re-enqueue on replay |
| Timeout semantics | attempt deadline vs run duration distinguished; runner cannot override terminal | sleep-based timeout that only works on one process |
| Retry policy | deterministic backoff with attempt count; exhausted → terminal once | unbounded retries; retries hidden from events |
| Failure honesty | 503 after commit is documented, durable queued state remains | claiming success when enqueue failed |
| Tests | failure cases beside happy paths; no sleeps in correctness tests; real PG/Redis integration exists | only happy-path tests; SQLite used as concurrency proof |
| Contract hygiene | stable error codes; bounded pagination; no unbounded list endpoints | 500s for expected errors; open-ended `LIMIT` |
| Docs ↔ code | design contract matches routes and statuses; Spec vs reality filled | design says one thing, tests assert another |

**Design-review questions the intern should answer before coding:** why is PostgreSQL the
source of truth rather than Redis; what exactly is inside the fingerprint; which timeout applies to
an inert runner versus a blocking subprocess later; what does `row_version` prevent that a status
check alone does not; which crash scenarios remain untested until M3.

## 10. Risks & mitigations

| Risk | Mitigation | Early signal |
|---|---|---|
| Scope creep from later milestones | out-of-scope list enforced; later idea recorded, not coded | PR mentions SSE/MCP/sandbox |
| Docker absent locally | build tests to pass without it; integration via CI; record status in report | compose step skipped silently |
| Flaky timing tests | injectable clock; no sleeps in unit tests | test passes only on retry |
| SQLite behaviour confused with PostgreSQL | integration suite mandatory before gate | concurrency test only runs on SQLite |
| Over-engineering the state machine | only M1 statuses; `blocked` reserved | extra statuses with no transition |

## 11. Interview prompts (answer out loud, 60-90 s each)

1. Why keep run state in PostgreSQL if Redis already stores queued jobs?
2. What exactly does an idempotency key cover?
3. Which timeout applies to an inert runner versus a real blocking subprocess later?
4. What does a version number prevent that a status check alone does not?
5. Which crash scenarios remain untested until M3?

Hint coverage lives in [`docs/INTERVIEW_PREP.md`](../INTERVIEW_PREP.md) §M1.

## 12. Hand-off to M2

Open questions carried forward (from design): which runner uses subprocess/container APIs and how
forced timeout termination is verified; how queue jobs reconcile after the post-commit dispatch
failure window; which attempt-owner fence prevents an old runner writing after stale recovery;
whether the cancellation contract needs a forced-kill grace period once real side effects exist.
