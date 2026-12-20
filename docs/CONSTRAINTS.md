# Engineering Constraints and Defaults

These are binding defaults, not aspirations. Change one only through an ADR linked from the
affected milestone.

## Runtime and dependencies

| Area | Default | Reason / revisit trigger |
|---|---|---|
| Python | 3.12 locally and in CI | typed SQLAlchemy and FastAPI support |
| API | FastAPI + Pydantic v2 | explicit schemas and generated API docs |
| Persistence | PostgreSQL 16 | relational run history and transactional transitions |
| Test database | SQLite plus explicit PostgreSQL integration tests | fast feedback without pretending dialects are identical |
| Queue | Redis 7 + RQ | small, inspectable queue for run identifiers |
| ORM/migrations | SQLAlchemy 2 + Alembic | explicit transaction boundaries and reproducible schema history |
| API server | Uvicorn | simple ASGI deployment |
| Unit tests | pytest, httpx, freezegun only if needed | avoid unnecessary test frameworks |
| Frontend | React + TypeScript in M5, not before | console is a later vertical slice |
| Deployment | Docker Compose first; kind/Kubernetes in M6 | prove service interaction before orchestration |

## Durability and concurrency

- PostgreSQL, not Redis or process memory, is authoritative for runs and run events.
- Queue messages carry a run UUID, not a mutable full run document.
- Every state transition has one explicit writer and one transaction boundary.
- A database row version or guarded update prevents stale writers from overwriting terminal state.
- An external side effect is outside a database transaction; the design must still make its retry
  behavior auditable. M1's fake runner performs no external side effects.
- Idempotency keys are scoped to the caller-provided agent name and request fingerprint.
  Reusing a key with different input returns `409 idempotency_conflict`.
- Timestamps are UTC; run deadlines are compared using an injectable clock in tests.
- Pagination is bounded; no unbounded `GET /runs` or event response.

## M1 limits

| Setting | Default | Notes |
|---|---:|---|
| `RUN_DEFAULT_TIMEOUT_SECONDS` | 30 | validated input allows 1–3600 |
| `RUN_DEFAULT_MAX_ATTEMPTS` | 3 | total attempts, not retries after the first |
| `RUN_RETRY_BASE_SECONDS` | 1 | exponential backoff with attempt index |
| `RUN_STALE_AFTER_SECONDS` | 60 | recovery candidate, not immediate failure |
| `API_DEFAULT_PAGE_SIZE` | 20 | maximum 100 |
| `RUN_INPUT_MAX_BYTES` | 16 KiB | approximate serialized input budget |
| Worker heartbeat | 5 seconds | meaningful only with a longer-running runner |

## M3 trigger, stream, lease, reaper, tracing and logging defaults

| Setting | Default | Notes |
|---|---:|---|
| `SCHEDULER_ENABLED` | `false` | worker starts the scheduler thread; compose sets `true` |
| `SCHEDULER_TICK_SECONDS` | `1` | scheduler tick interval; lock id is a code constant |
| `WEBHOOK_SECRETS` | `{}` (empty) | JSON object mapping source -> HMAC secret; empty means every source returns 404 |
| Webhook timestamp skew | ±300 s | fixed code constant (`WEBHOOK_TIMESTAMP_SKEW_SECONDS`) |
| `SSE_POLL_MS` | `300` | SSE DB poll interval |
| `SSE_HEARTBEAT_SECONDS` | `15` | `: ping` comment heartbeat interval |
| `HEARTBEAT_SECONDS` | `5` | worker heartbeat interval extending the lease |
| `LEASE_TTL_SECONDS` | `30` | per-attempt lease expiry (lease timestamps use the injectable clock; DB-clock skew item open for M3 close) |
| `REAPER_ENABLED` | `false` | worker starts the reaper thread; compose sets `true` |
| `REAPER_TICK_SECONDS` | `1` | reaper tick interval |
| `REAPER_GRACE_SECONDS` | `10` | grace beyond lease expiry before recovery |
| `OTEL_ENABLED` | `false` | enables the OTel SDK tracer provider; compose sets `true`; without an OTLP endpoint spans are local/dropped |
| `LOG_JSON` | `false` | configures API root JSON logging; compose sets `true`; the worker entrypoint always configures JSON logging |
| `RECONCILE_ENABLED` | `false` | worker starts the Redis restart reconciliation thread; compose sets `true` |
| `RECONCILE_TICK_SECONDS` | `5` | reconciler tick interval |
| `RECONCILE_AGE_SECONDS` | `30` | minimum queued age (`now - available_at`) before a run with no queue/scheduled job is re-enqueued; started jobs are ignored |
| RQ delayed retry scheduler | tick 1 s, lock TTL 5 s | every worker runs RetryScheduler (RQ worker uses `with_scheduler=False`); delayed jobs are scheduled at a whole-UTC-second ceiling >= run `available_at` |

## Security

- `.env` and service credentials are ignored; `.env.example` documents names only.
- Production containers use a non-root user. Docker socket mounting is not an M1 requirement
  and is assessed as a privileged boundary in M2 before implementation.
- No untrusted code executes inside the API process. M1 uses only an inert `EchoRunner`.
- Tool arguments and logs must not implicitly trust prompt text or emit secret values.
- Frontend output is escaped by the framework; dangerous HTML injection is prohibited.

## Local environment reality

Docker was not available on the development machine when M1 began. Local unit/API tests
therefore run with in-memory repository/queue doubles. PostgreSQL, Redis and Compose checks are
kept as separate integration jobs and must not be described as locally verified until their
logs exist.

**Update 2026-12-17:** Docker Desktop 4.103.0 (Engine 29.10.2, Compose v5.8.1, WSL2 backend) is
now installed on the development machine. The M1 compose stack, smoke run and 201/200/409
transcript were repeated locally and passed (`reports/m1-verification.md` §1a); host and Docker
VM limits are recorded in `reports/m2-environment.md`. Unit/API tests still use in-memory
adapters; PostgreSQL/Redis integration tests remain a separate CI job (or a local run against
services, which must be recorded before being claimed).

## Performance evidence

- Every benchmark records hardware, OS, run count, file count/size distribution, cache state,
  warm-up, baseline, and implementation revision.
- Percentiles are computed from raw samples retained in machine-readable form.
- A speedup claim must name its baseline. Absolute numbers from different machines are not mixed.
- Correctness of snapshot manifests and run state is checked before benchmark timings.

## Cost

- Default local execution requires no paid LLM API.
- Model calls are not introduced before M4; costs are logged per run once they exist.
- CI jobs with real services remain short and deterministic; expensive load tests run separately.
