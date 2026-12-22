# 001 — Durable Run Control Plane

| Field | Value |
|---|---|
| Author | Nguyen Hong Nhat Long |
| Date | 2026-12-17 |
| Status | implemented and verified in M1 (2026-12-17); see `reports/m1-verification.md` |
| Milestone | [M1-foundation.md](../milestones/M1-foundation.md) |
| Related ADRs | [001-foundation-stack.md](../adr/001-foundation-stack.md) |

## Problem

The platform needs one durable run contract before adding isolated execution and agent tools.
API clients require replay-safe creation, operators require an accurate lifecycle, and workers
need retry/cancellation semantics that do not depend on in-process state.

## Goals and non-goals

Goals are durable runs/events, explicit state transitions, idempotent create/cancel, bounded
retries and execution timeout, filterable API history, and real PostgreSQL/Redis adapters.
M1 non-goals are real untrusted code, side-effect compensation, SSE, scheduler, MCP, tracing,
browser UI, sandboxing, and claim of complete crash recovery.

## Data contracts

`AgentVersion` is represented in M1 by an agent name and semantic version string persisted on
the run; registry/configuration hashing belongs to M5.

`Run`:

| Field | Type | Meaning |
|---|---|---|
| `id` | UUID | public and queue identifier |
| `agent_name` | string, 1–100 | idempotency scope and filter |
| `agent_version` | string, 1–64 | caller-declared immutable version label for M1 |
| `trigger_type` | `api` | later values added in M3 |
| `input` | JSON object | M1 `message`, optional `work_seconds`, `fail_times` |
| `request_hash` | SHA-256 hex | canonical semantic create-request fingerprint |
| `idempotency_key` | string | required header, 8–128 chars |
| `status` | enum | `queued/running/blocked/succeeded/failed/timed_out/cancelled` |
| `attempt`, `max_attempts` | int | actual starts; 1–10 total attempts |
| `timeout_seconds` | int | 1–3600 deadline per attempt |
| `available_at` | UTC datetime | retry eligibility |
| `started_at`, `finished_at`, `heartbeat_at`, `deadline_at` | nullable UTC | lifecycle timing/fencing |
| `row_version` | int | stale-writer guard, starts at 1 |
| `output` | nullable JSON object | successful inert runner output |
| `error_code`, `error_message` | nullable bounded strings | safe failure taxonomy/detail |
| `created_at`, `updated_at` | UTC datetime | stable audit ordering |

`RunEvent`: UUID `id`, `run_id`, `seq`, `type`, nullable `from_status`, `to_status`, `attempt`,
`code`, bounded `message`, safe JSON `details`, `created_at`. Unique `(run_id, seq)`.

Indexes support `(created_at,id)`, partial/status filtering, `(agent_name,created_at,id)`, and
ordered `(run_id,seq)`. Concurrency correctness does not rely on an index alone.

## API contract

```text
POST /runs
Headers: Idempotency-Key: 8..128 chars
Body: {
  "agent_name": "echo",
  "agent_version": "0.1.0",
  "input": {"message": "hello", "work_seconds": 0.0, "fail_times": 0},
  "timeout_seconds": 30,
  "max_attempts": 3
}
201 new / 200 identical replay / 409 idempotency_conflict / 422 validation
Response: run resource (no cleartext secret material)
```

Canonical fingerprint is SHA-256 over JSON containing agent name, agent version, input, timeout,
and max attempts with sorted keys and normalized JSON. The key alone does not identify a body.

```text
GET /runs?status=queued&agent_name=echo&limit=20&offset=0 -> {items,limit,offset,count}
GET /runs/{uuid} -> run resource or 404 run_not_found
GET /runs/{uuid}/events?limit=20&offset=0 -> {items,limit,offset,count}
POST /runs/{uuid}/cancel -> cancel requested or terminal cancelled; 409 for terminal run
GET /health/live -> {"status":"ok"}
GET /health/ready -> readiness plus database/queue status, 503 when not ready
```

## State machine

```text
queued --claim--> running --success--> succeeded
  |                  | transient + attempts left -> queued (retry event)
  |                  | permanent/exhausted -------> failed
  |                  | execution timeout ---------> timed_out
  | cancel queued --> cancelled
  | cancel running -> running(cancel_requested flag) -> cancelled
running --stale recovery policy--> queued or failed (reported; M3 fencing/chaos)
M4: running -> blocked (approval, lease released) -> running (same attempt resume) / cancelled
```

`blocked` is a public status: M4-T08 adds `running -> blocked` for approval gates; M4-T09
records approve/deny decisions; M4-T10 resumes an approved run with `blocked -> running` on the
same attempt token/cursor (direct, so the normal queued claim cannot mint a new attempt).
`blocked -> cancelled` is reserved for cancellation. No other transition enters or leaves
blocked. Terminal runs are immutable. Rejecting an illegal transition raises `InvalidTransition`;
it never silently returns success.

## Writer and transaction rules

- Create is one DB transaction for run + `created` + `queued` events. Dispatch occurs after commit.
- If dispatch fails after commit, creation returns `503 queue_unavailable` while retaining
  durable queued state for reconciliation; this is deliberately not a false success.
- The worker claim guards `status=queued`, `available_at<=now`, and current `row_version`.
- The worker completion guards `status=running`, `row_version`, `attempt`, and heartbeat owner
  when M3 adds ownership. Any guard miss contributes zero rows and emits no contradictory event.
- M1 does not put runner execution inside a DB transaction. `EchoRunner` has no external side
  effects; M2 documents side effects/compensation rather than assuming atomicity.
- In-memory adapters use a lock for deterministic concurrency tests. PostgreSQL integration
  tests are required to verify the actual database implementation.

## Runner and timing

M1 runner input:

- `message` string (required, max 2,000 characters);
- `work_seconds` float 0–30, optional bounded inert work;
- `fail_times` int 0–10, optional fake transient failure count for retry tests.

A timeout marks an attempt `timed_out`. The inert runner uses interruptible waits in small
intervals and checks cancellation/deadline; a real subprocess/container kill is an M2 concern.
Retries use `min(base * 2**(attempt-1), cap)` from configuration and are tested with a fake clock.

## Failure modes

| Failure | Behavior | API/user result | Detection |
|---|---|---|---|
| duplicate same request/key | return original, never re-enqueue | 200 | fingerprint + persistence |
| same key/different body | no new run | 409 `idempotency_conflict` | hash mismatch |
| enqueue after commit fails | queued durable state remains, no false running | 503 `queue_unavailable` | queue adapter exception |
| worker transient error | retry with backoff while attempts remain | run queued/retry event | error class + attempt |
| worker permanent/exhausted error | terminal failure once | failed run | guarded update |
| runner exceeds deadline | attempt timeout, no runner success override | timed_out run | deadline/heartbeat |
| cancel queued | no worker execution | cancelled run | guarded transition |
| cancel running | cooperative cancellation near bounded runner | cancelled or already-terminal per race | flag + transition guard |
| unknown/invalid UUID | stable error | 404 `run_not_found` | route validation |
| terminal cancellation | no new event | 409 `invalid_transition` | state machine |
| DB unavailable | readiness false; operations no fake local fallback | 503/health degraded | health/database probe |

## Rollout and rollback

Run `alembic upgrade head` before API/worker traffic. Rollback M1 by stopping workers and using
the prior compatible API/image; no existing production data is assumed. Migration downgrade
exists for development, not as an untested operational promise.

## Verification plan

Unit/API tests require no external services. CI integration jobs require PostgreSQL 16 and Redis 7,
exercise actual adapters and worker flow, and test DB idempotency races. Compose smoke checks
health + one successful run. Local Docker absence is recorded in `reports/m1-verification.md`.

## Options considered

| Option | Reason not selected | Chosen alternative |
|---|---|---|
| Redis is the run source of truth | restart/persistence and relational querying complicate lifecycle guarantees | PostgreSQL authoritative, Redis dispatch only |
| Celery + full task framework | more operational surface than M1 needs | RQ with explicit run lifecycle in our code |
| synchronous API execution | conflates request latency with run duration and loses dispatch semantics | queued worker |
| ORM per model for all M1 contracts | unnecessary registry before versions exist | run-local name/version; registry in M5 |
| SQLite-only verification | cannot prove PostgreSQL locking/constraint behavior | fast local + real integration CI |

## Spec vs reality

Implemented and verified in M1 (commit `c2005e9`, CI run
<https://github.com/nhatlong220804/agent-runtime-platform/actions/runs/50032044745>, evidence in
[`reports/m1-verification.md`](../../reports/m1-verification.md)). Divergences and clarifications
observed during implementation:

| Spec | Reality | Note |
|---|---|---|
| validation: FastAPI 422 | domain errors use `{"error": {"code", "message"}}`; request-schema validation (422) uses FastAPI's default `{"detail": [...]}` | two shapes exist; clients should tolerate both; a unified envelope is a later review item |
| event taxonomy lists `run.heartbeat` | heartbeats update `heartbeat_at` only; no event emitted per tick | avoids one event per second per run; transition and retry events are unchanged |
| completion guards heartbeat owner when M3 adds ownership | M1 completion guards `status=running`, `row_version`, `attempt`; stale recovery is a requeue/fail primitive without attempt-token fencing | M3 leases + attempt token replace it |
| dispatch failure after commit | returns 503 `queue_unavailable` and leaves a durable `queued` row; no automatic outbox reconciliation yet | matches the failure-mode table; reconciliation is an open question for M2/M3 |
| `POST /runs/{uuid}/cancel` on running run | sets `cancel_requested=true` without bumping `row_version` (guarded on status + flag false); worker calls `finish_cancelled` | keeps the worker's in-flight guarded completion valid; repeated cancel is idempotent and emits no extra event |
| timeout semantics | execution timeout is terminal (`timed_out`), not retried | retries apply to transient runner errors only while attempts remain |
| ORM insert ordering | `SqlRepository.create_run` flushes the `runs` row before inserting `run_events` | models have no ORM relationship; without the flush PostgreSQL rejects the FK (found by the CI integration job, fixed in `e0747e3`) |
| Docker/Compose locally | At the M1 gate Docker was absent, so compose smoke ran on the GitHub Actions `compose-smoke` job first; Docker Desktop 4.103.0 (WSL2) was installed later the same day and compose + smoke + 201/200/409 transcript passed locally | `reports/m1-verification.md` §1a, `reports/m2-environment.md`; local unit/API tests still use in-memory adapters + fake clock/queue |

## Open questions for M2/M3

- Which runner uses a subprocess/container API and how is forcible timeout termination verified?
- How are queue jobs reconciled after the post-commit dispatch failure window?
- Which attempt-owner fence best prevents an old runner writing after stale recovery?
- Does the cancellation contract need a forced-kill grace period once real side effects exist?
