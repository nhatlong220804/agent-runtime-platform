# Design Notes — Architectural Patterns and Production Considerations

| Field | Value |
|---|---|
| Status | living document — updated as we measure, learn or change a decision |
| Last updated | 2026-12-17 |
| Scope | Why the platform is structured this way, what holds up under production pressure, what is still planned, and what remains unverified |
| Related | [architecture.md](architecture.md) · [design/001](design/001-runtime.md) · [design/002](design/002-sandbox-workspace.md) · [design/003](design/003-scheduler-observability-recovery.md) · [ADRs](adr/) · [bug_log.md](bug_log.md) |

This document is intentionally kept current. When a benchmark replaces an estimate, a milestone
changes a boundary, a real failure is found, or a design pattern is adopted/rejected, add a row
to the [Update log](#update-log) and correct the relevant section. Keep the honesty rules:
implemented behavior links to code/tests/reports, planned work is labelled as planned, and
unmeasured numbers are marked **not measured**.

## 1. Architectural patterns (why this structure)

| Pattern | Where it lives | Status today | Evidence |
|---|---|---|---|
| Single source of truth + thin queue (Claim-Check) | PostgreSQL `runs`/`run_events`; Redis/RQ carries run ids only | implemented | [design/001](design/001-runtime.md), [adr/001](adr/001-foundation-stack.md), `tests/integration/test_redis_rq.py` |
| Fault tolerance: claim, heartbeat, retry, event history | guarded transitions, backoff retry, `run_events`, stale-running recovery primitive | partial — attempt-token fencing and reaper are M3 | [adr/005](adr/005-recovery-fencing.md), `tests/unit/test_worker.py`, `tests/integration/test_postgres_repository.py` |
| Ephemeral execution: one container per attempt | `DockerSandboxRunner` starts a fresh non-root container per attempt and removes it | implemented + inspect-tested | [adr/003](adr/003-sandbox-isolation.md), [reports/sandbox_security.md](../reports/sandbox_security.md) |
| Resource control + versioned output | bounded stdout/stderr refs with truncation flags, `Manifest` schema v1, CAS blobs, run limits | implemented for M1/M2 scope | `tests/unit/test_output_capture.py`, `tests/unit/test_workspace_manifest.py`, `tests/unit/test_blob_store.py` |
| Guarded concurrency + single terminal writer | `UPDATE ... WHERE row_version=? AND status=?`; runner returns facts, worker writes terminal | implemented | `tests/integration/test_postgres_repository.py`, `tests/unit/test_worker.py` |
| Idempotent create by semantic fingerprint | `Idempotency-Key` scoped by `agent_name` + canonical SHA-256 request hash | implemented | `tests/api/test_api.py`, `tests/unit/test_service.py` |
| Fail-closed content-addressed workspace | manifest validation, preflight blob verify, staging restore, post-write hash check | implemented for M2 scope | `tests/unit/test_workspace_fixtures.py`, `reports/sandbox_security.md` |

### 1.1 Single source of truth + thin queue (Claim-Check)

PostgreSQL owns run state, transitions and event history; Redis/RQ transports only the run id
and schedules retries. Redis can be restarted or lose a job without losing the run: state
remains queryable in PostgreSQL and dispatch can be reconciled from durable rows. The queue stays
small and cheap because payloads are identifiers, not run documents or logs. The cost is that
dispatch and state commit are two steps: if enqueue fails after the database commit, the API
returns `503 queue_unavailable` and leaves a durable `queued` row for reconciliation instead of
pretending the run started. Automatic outbox/reconciliation scanning is planned for M3.

### 1.2 Fault tolerance: claim · heartbeat · retry · `run_events`

Each transition goes through guarded updates on `status` and `row_version`, so a stale or
duplicate worker affects zero rows and emits no contradictory event. Transient failures retry
with deterministic exponential backoff while attempts remain; exhaustion and permanent failures
produce one terminal event. The ordered `run_events` table is the audit trail an operator reads
to answer why a run is queued, retrying, blocked, failed or timed out.

Current boundary to keep visible: M1/M2 complete the guarded lifecycle and a stale-running
recovery primitive only. Attempt-token fencing, a continuous reaper loop, lease renewal while a
container executes, and chaos measurements are M3 work (ADR 005). A killed worker cannot write a
second terminal state because its guarded update fails after recovery, but full zombie-worker
immunity still needs the M3 attempt token and tests.

### 1.3 Ephemeral execution: one container per attempt

Every attempt gets a new Docker container instead of reusing a long-lived one. An agent cannot
inherit files, environment or in-memory state from a previous attempt or another run: the
workspace is a fresh tmpfs `/work`, the root filesystem is read-only, and the container is
removed after the attempt. Combined with uid `10001:10001`, `--cap-drop ALL`,
`no-new-privileges`, `network none`, pids/memory/CPU/wall limits and never mounting the Docker
socket, this keeps state-leak and cross-run contamination risk low. The trade-off is startup
latency and per-attempt overhead — covered in §2.1.

### 1.4 Resource control: bounded output refs + manifest v1

A chatty or malicious workload must not exhaust worker memory or the host disk. Both pipes are
drained by reader threads while only the first `output_bytes` are persisted, and overflow is
reported through truncation flags on the run output rather than hidden. Wall-clock expiry uses
SIGTERM, a grace period, then SIGKILL for trap-ignoring workloads; pids, memory, CPU and a
tmpfs workspace bound the rest of the container.

Workspace state uses a deterministic manifest schema with an explicit `schema_version`; unknown
versions, unsorted/duplicate entries, unsafe paths and escaping symlink targets fail closed.
Versioning the manifest from day one gives a place to evolve formats with backward compatibility
instead of silently changing semantics. File content is content-addressed under
`blobs/sha256/<first2>/<full64>`; restores pre-verify blobs, write into a staging directory,
verify each written file's size and hash, and swap into place only on success. Output refs are
still plain store paths (`outputs/<run>/<attempt>/…`), not CAS blobs; unifying them is optional
future cleanup, not a correctness requirement.

### 1.5 Additional patterns worth noting

- **Single terminal writer:** sandboxes return facts (`exit_code`, `timed_out`, `oom_killed`,
  refs, `error`); the worker maps them to typed errors and is the only component that writes
  terminal run state. Timeout, OOM, non-zero exit, missing image and daemon outage all have
  distinct outcomes in the event history.
- **Idempotency is semantic, not a dictionary lookup:** a replay with the same key must match the
  canonical fingerprint of agent name/version, input, timeout and attempts; identical replays
  return 200 without re-enqueueing, conflicting bodies return 409, and the unique constraint is
  verified under a real PostgreSQL concurrency test.
- **Fail closed by default:** corrupt/missing blobs, malformed manifests, escaping symlinks,
  stale attempts and restore write failures raise errors and leave no partial destination. The
  only exception is explicitly reported as truncation in output refs.

## 2. Production considerations and challenges

These are the main technical questions to revisit before operating the platform for real users.
None of the items in this section is a claim that the current repository is production-ready.

| Concern | Current state | What to strengthen for real deployment | Trigger / owner doc |
|---|---|---|---|
| Cold start latency | one fresh Docker container per attempt; per-run container startup latency **not measured** in this repository yet (do not quote a number until a report exists) | benchmark startup vs execution vs workspace restore; consider a warm container pool or microVM (e.g. Firecracker) if short-run latency is dominated by startup; weigh warm-pool isolation/reset cost | M2/M3 benchmarks; [adr/003](adr/003-sandbox-isolation.md) revisit trigger |
| Docker isolation depth | default Docker container boundary with uid 10001, cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs `/work`, network none, limits; Docker daemon is trusted and only the worker talks to it | Docker shares the host kernel. For truly untrusted multi-tenant code, run workloads under a hardened runtime such as gVisor or Kata Containers (or microVMs), add a container-escape review, and keep publishing the threat model | [adr/003](adr/003-sandbox-isolation.md), [THREAT_MODEL.md](THREAT_MODEL.md) |
| Observability scope | `run_events` table + `/health/live`/`/health/ready`; no OpenTelemetry, Prometheus or structured logs yet | instrument **all tiers**, not only the API: FastAPI control plane, worker, Redis/RQ queue, PostgreSQL, Docker sandbox and workspace store; propagate `traceparent` through RQ job metadata and correlate spans/logs/metrics by `run_id` + `attempt`; distinguish queue wait, container start, restore, execution, kill, snapshot and completion; keep Prometheus labels low-cardinality; redact secrets and treat tool output as untrusted in logs | M3 ([design/003](design/003-scheduler-observability-recovery.md), [adr/007](adr/007-observability-standard.md)); the dashed observability line in [architecture.md](architecture.md) is a sketch, not the final instrumentation scope |

### 2.1 Cold start latency

Creating a container per attempt buys isolation and a clean workspace at the cost of container
startup time on every run. Container startup can add meaningful latency (from hundreds of
milliseconds to seconds depending on image availability, storage driver and host), but this
repository has **not measured its own cold-start distribution yet** — the M2 benchmark and M3
load/chaos harnesses must record it before any number is quoted.

If measured startup dominates short runs, the options are: keep pinned images warm on workers,
use a small base image, reduce workspace restore time, or add a warm pool / microVM sandbox
(Firecracker). A warm pool trades isolation cleanliness for latency: containers must be reset or
recreated safely between attempts so no data crosses runs. The revisit trigger in ADR 003 is
"measured container startup dominates run latency on short runs".

### 2.2 Docker isolation depth

Docker namespaces, cgroups and the controls above provide a practical boundary for many
workloads, but containers share the host kernel. The daemon is a privileged single-host
dependency; the worker is its only client and agent containers never receive the Docker socket.
For multi-tenant or fully untrusted code, treat Docker as the baseline and evaluate gVisor
(user-space kernel), Kata Containers (lightweight VM) or Firecracker microVMs for stronger
isolation, then re-test throughput and startup cost. The current repo does not claim escape-proof
isolation and has no container-escape audit.

### 2.3 Observability scope (end-to-end trace of a `run_id`)

The architecture sketch shows observability near the API for readability; real operation needs
telemetry from every tier. A run must be traceable from HTTP request → PostgreSQL commit →
RQ enqueue → worker claim → container start/exec/kill → workspace restore/snapshot → terminal
event. That means:

- **Tracing:** one trace per attempt linked across API, queue and worker via `traceparent` in RQ
  job metadata; spans for queue wait, claim, sandbox start, execute/terminate, workspace
  operations and completion; attributes include `run_id`, `attempt` and terminal outcome.
- **Metrics:** low-cardinality counters/histograms for run states, retry reasons, queue wait,
  sandbox startup/execution latency, OOM/timeout counts, workspace restore/snapshot latency and
  store size — never per-run ids as Prometheus labels.
- **Logs:** structured JSON logs from API, worker, scheduler/reaper and sandbox wrapper carrying
  `run_id`/`attempt`, with secrets and untrusted output redacted.
- **Health/readiness:** database and queue probes exist today; sandbox/workspace store readiness
  and degradation behavior need explicit reporting.

M3 is where this is implemented and measured; until then the event table is the only durable
audit trail and there are no OTel/Prometheus/JSON-log claims.

### 2.4 Other production concerns to keep on the list

- **Post-commit dispatch window:** a failed enqueue returns 503 and leaves a durable `queued`
  row; an automatic reconciliation/outbox scan is needed after Redis restarts (M3).
- **At-least-once delivery:** duplicate RQ jobs are expected; the claim guard prevents double
  ownership, but non-idempotent external side effects need their own idempotency/compensation
  policy once real tools exist (M2/M4).
- **Secrets and egress:** no secret injection or egress allowlist exists yet (egress is `none`
  only); API authentication is absent (single trusted caller assumption). Do not expose the
  compose stack publicly.
- **Workspace authorization:** a content hash proves integrity, not permission; cross-run access
  control is a policy question for the tool/model gateway (M4).
- **Platform limits:** Windows long paths (`MAX_PATH`) limit some workspace fixture filenames;
  Docker daemon outage is mapped to a transient sandbox error; there is no high availability or
  multi-host scheduler yet.
- **Backup/rollback/migrations:** PostgreSQL migrations exist (`alembic upgrade head`); backup,
  restore drills, rollback verification and SLOs are M6 deliverables before any release tag.

## 3. Update log

| Date | Change | Why / evidence |
|---|---|---|
| 2026-12-17 | Initial design notes: architectural patterns (thin queue/Claim-Check, fault tolerance, ephemeral one-container-per-attempt, bounded output + manifest v1, single terminal writer, idempotency, fail-closed workspace), three production challenges (cold start, Docker isolation depth, cross-tier observability) and additional production concerns | Created from M1/M2 architecture review; links to `docs/architecture.md`, ADRs, `design/002` Spec vs reality and `reports/sandbox_security.md` |

### How to update this file

1. Update the affected section's **Status** / table row so it matches the code and reports.
2. Add a row to the [Update log](#update-log) with date, change and evidence link (test, report,
   ADR, or bug id).
3. Replace estimates with measured numbers only after the report exists; if not measured, write
   **not measured**.
4. If a design decision changes, record it in the ADR first and link it here.
