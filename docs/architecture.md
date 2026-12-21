# Architecture

The platform separates the **control plane** (durable run state and lifecycle) from the
**execution boundary** (sandboxes and workspace state). PostgreSQL is authoritative; Redis/RQ
carries run identifiers only; the worker is the single writer of terminal transitions.

## Component map

```mermaid
flowchart TB
  subgraph Control["Control plane (M1-M3, implemented)"]
    API[FastAPI app<br/>runs · schedules · webhooks · events/SSE · metrics · health · MCP registry]
    SVC[RunService + ScheduleService + McpRegistry]
    REPO[SqlRepository / InMemoryRepository]
    Q[RQQueue adapter]
    API --> SVC --> REPO
    API --> Q
  end

  subgraph Data["State (M1-M3, implemented)"]
    PG[(PostgreSQL 16<br/>runs · run_events · schedules · M4 registry/policy tables)]
    Redis[(Redis 7 / RQ<br/>run ids only)]
  end
  REPO --> PG
  Q --> Redis

  subgraph Exec["Execution (M2-M3, implemented)"]
    W[Worker<br/>claim · heartbeat · retry · deadline]
    WK[SandboxTaskRunner<br/>facts -> lifecycle errors]
    SB[DockerSandboxRunner<br/>one container per attempt]
    OUT[OutputStore<br/>bounded stdout/stderr refs]
    WS[Workspace store<br/>manifest v1 · CAS blobs · verified restore]
    W --> WK --> SB
    SB --> OUT
    SB -.-> WS
  end
  Redis --> W
  W --> SVC

  subgraph Recover["Triggers + recovery + observability (M3, implemented)"]
    TR[Triggers: API · cron · webhook · chat]
    REAP[Lease reaper<br/>token fencing · backoff · fail/cancel]
    RECON[Redis restart reconciler<br/>5 s tick · 30 s queued age]
    OBS[OpenTelemetry · Prometheus · JSON logs · SSE]
  end
  TR --> API
  REAP --> REPO
  RECON --> REPO
  SVC -.-> OBS

  subgraph Later["In progress / designed (M4-M6)"]
    GW[MCP tool gateway · policy · approvals · budgets<br/>M4-T01..T04 registry + adapters implemented]
    UI[React read-only console · version diff<br/>M5]
  end
  W -.-> GW
  UI -.-> API
```

## Run lifecycle

```text
queued --claim--> running --exit 0-------------> succeeded
  |                  | transient + attempts left -> queued (backoff, run.retry_scheduled)
  |                  | permanent / exhausted -----> failed
  |                  | wall-clock timeout ---------> timed_out
  |                  | OOM kill -------------------> failed (sandbox_oom)
  | cancel queued --> cancelled
  | cancel running -> running(cancel_requested) -> cancelled
running --stale recovery primitive--> queued | failed   (M3 adds attempt-token fencing)
M4: queued/running -> blocked (approval) -> queued/cancelled
```

`blocked` is defined as a public status but has no transition until M4. Terminal runs are
immutable. Illegal transitions raise `InvalidTransition`; they never return success.

## Data and invariants

- **`runs`**: identity, agent name/version, trigger type, input, canonical SHA-256
  `request_hash`, `idempotency_key`, status, attempt counts, timeout, `available_at`,
  `deadline_at`, `heartbeat_at`, `row_version`, output, bounded error code/message, timestamps.
  Unique `(agent_name, idempotency_key)`.
- **`run_events`**: append-only history with unique `(run_id, seq)`; ordered pagination by
  `seq`. Events are emitted for transitions and retries, not for heartbeat ticks.
- **Guarded updates**: every write is `UPDATE ... WHERE id=? AND row_version=? AND status=?`
  (plus optional conditions such as `cancel_requested=false`). Zero rows means a stale writer.
- **Idempotent create**: first request commits the run and `run.created` + `run.queued` events in
  one transaction, then dispatches; an identical replay compares the canonical fingerprint and
  returns 200 without re-enqueueing; a different body with the same key returns 409. If dispatch
  fails after commit, the API returns 503 `queue_unavailable` and the durable `queued` row remains.
- **Retry policy**: transient failures requeue with `min(base * 2**(attempt-1), cap)` while
  `attempt < max_attempts`; exhaustion fails once with `runner_exhausted`. Timeout is terminal.
- **Cancellation**: queued runs transition directly to `cancelled`; running runs set a flag
  guarded without bumping `row_version`, and the worker calls `finish_cancelled` cooperatively.

## Sandbox boundary (M2)

- One container per attempt, started by the worker process; no container ever sees
  `/var/run/docker.sock`, bind mounts, devices or published ports.
- Isolation controls (asserted from `docker inspect`): uid/gid `10001:10001`, `--cap-drop ALL`,
  `no-new-privileges`, read-only rootfs, tmpfs `/work` (`rw,noexec,nosuid,nodev`, owned by
  `10001:10001`, mode `1777`), `network none`, pids/memory/memory-swap/CPU limits, wall-clock
  timeout. See [`adr/003-sandbox-isolation.md`](adr/003-sandbox-isolation.md) and
  [`reports/sandbox_security.md`](../reports/sandbox_security.md).
- The runner returns facts (`exit_code`, `timed_out`, `oom_killed`, `duration_ms`, output refs and
  truncation flags, `error`). `SandboxTaskRunner` maps facts to typed errors and the worker writes
  the single terminal state.
- Output: reader threads drain both pipes, storing at most `output_bytes` under
  `STORE_DIR/outputs/<run_id>/<attempt>/{stdout,stderr}.txt` via temp file + `os.replace`.
- Timeout: `SIGTERM`, poll container state up to `grace_seconds` (default 5 s), then `SIGKILL`.
- Workspace manifest v1: deterministic canonical JSON, sorted relative entries
  (`file`/`dir`/`symlink`), sha256/size/mode, stats with dedup ratio, path-normalisation and
  symlink-containment validation.
- Workspace store: content-addressed blobs at `blobs/sha256/<first2>/<full64>` written via temp
  file + `os.replace`; snapshots store blobs + manifest under `manifests/<run_id>/<attempt>.json`;
  restore pre-validates the manifest and every blob, writes to a staging directory, verifies each
  restored file's size and SHA-256, and swaps into place only on success. Corrupt or missing
  blobs fail closed with the blob hash named and no partial destination. Profile-driven path/
  directory caching plus the full 20k/50k × dupes 0/30/70% benchmark are complete; `tar` remains
  the fastest baseline and incremental warm snapshot is 31–35% faster than copy but slower than
  `tar`, so no speedup is claimed (see `reports/snapshot_benchmark.md`).

## Trust zones and boundaries

| Zone | Trust | Control |
|---|---|---|
| Client → API | untrusted input | Pydantic schema, domain bounds, error envelope |
| API ↔ PostgreSQL | trusted | guarded updates, constraints, migrations |
| API ↔ Redis/RQ | trusted transport | run ids only; no authoritative state |
| Worker → Docker daemon | privileged boundary | worker is the only daemon client; agent containers never mount the socket |
| Agent container → workspace | untrusted | non-root, read-only rootfs, tmpfs `/work`, no network, limits |
| MCP tools (M4) | untrusted output | gateway-only invocation, schema validation, policy, audit |

Full threat model: [`THREAT_MODEL.md`](THREAT_MODEL.md).
