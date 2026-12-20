# Case Study — Building the Durable Run Foundation and Sandbox

This is a working case study of the first two milestones: what the platform had to guarantee,
which decisions were made, which bugs the tests and CI caught, and what remains unproven.

## Problem

Running an AI agent reliably is a systems problem. The same packaged workload must be created
safely from an API, survive retries and worker failures, run in an isolated environment with
bounded resources, and produce an auditable history. A queueing wrapper around a function call
does not provide any of that: duplicate submissions create duplicate work, a timeout can race a
completion, and an untrusted agent has access to whatever the worker has access to.

## Decisions

| Decision | Alternative considered | Why this one |
|---|---|---|
| PostgreSQL is the authoritative run state; Redis/RQ carries only run ids | Redis as source of truth | lifecycle queries, constraints and transaction boundaries belong in a relational database; queue loss cannot lose runs (ADR 001) |
| Guarded `UPDATE ... WHERE row_version=? AND status=?` for every transition | read-modify-write or status-only guard | two workers or a late writer must affect zero rows rather than overwrite a newer state (design 001) |
| Idempotency = `agent_name` + `Idempotency-Key` + canonical request fingerprint | key alone in a dictionary | replay must compare semantic content (agent version, input, timeout, attempts) and work across processes and restarts |
| Runner returns facts; only the worker writes terminal state | runner updates the run directly | one terminal writer keeps timeout/cancel/OOM races auditable and testable |
| Container per attempt with isolation controls | subprocess + rlimits | a real boundary with inspectable controls; the Docker daemon stays the worker's privileged dependency (ADR 003) |
| Bounded output with streaming drain and truncation flags | `capture_output=True` or no output | a noisy container must not exhaust worker memory or block on a full pipe, and truncation must be visible |
| SIGTERM → grace → SIGKILL | immediate SIGKILL | cooperative agents can exit cleanly; SIGKILL is reserved for trap-ignoring workloads |
| Deterministic manifest v1 before any benchmark | optimize snapshots first | speed is meaningless until restore equivalence, path safety and integrity checks exist |

## What the tests and CI caught

1. **PostgreSQL rejected the first insert order.** The integration job failed 11/12 tests with a
   `run_events` foreign-key violation: without an ORM relationship SQLAlchemy did not order the
   parent `runs` insert before child events. Fixed by flushing the run row before inserting
   events (`e0747e3`). The in-memory adapter could not catch this class of bug.
2. **A tmpfs directory owned by root is not writable by uid 10001.** The first hardened sandbox
   run failed to write to `/work`; mounting the tmpfs with `uid=10001,gid=10001,mode=1777` fixed
   it and the options are now asserted from `docker inspect`.
3. **OOM is environment-sensitive.** The first OOM test allocated one 200 MiB `bytearray`; on
   Docker Desktop the kernel OOM-killed it, while on the GitHub Actions runner Python raised
   `MemoryError` (exit 1, `OOMKilled=false`) and mapped to the wrong error code. The fixture now
   allocates touched 1 MiB chunks in a loop so the cgroup OOM killer fires on both (`d91cdfa`).
4. **Timeout handling needed two stages.** The initial timeout path used the default `docker
   kill` signal (SIGKILL). The signal tests now prove a handler-driven exit (code 143) before
   grace expires and a trap-ignoring container killed with 137 only after grace.
5. **A fast start raced the inspect test.** Moving to `Popen` made container creation observable
   before it was running; the helper now waits for `State.Running` to be true before asserting.

Details and evidence are in [`bug_log.md`](bug_log.md), [`reports/m1-verification.md`](../reports/m1-verification.md)
and [`reports/sandbox_security.md`](../reports/sandbox_security.md).

## What is measured today

- M1: 80 unit/API tests, 12 integration tests on real PostgreSQL 16 + Redis 7, and a compose
  smoke run where an API-created run completes through a real RQ worker with ordered events.
- M2 (in progress): 17 Docker integration tests (exit/timeout/OOM/image-missing mapping, live
  `docker inspect` isolation controls, bounded output + truncation, SIGTERM/grace/SIGKILL), 34
  passed + 1 skipped manifest tests, 21 blob store/snapshot/restore tests and 23 restore
  fixture/property cases (seeded random trees, Unicode/empty/large files, traversal and symlink
  escapes, stale attempts, failure cleanup, concurrent snapshot/restore). T09 pilot adds a
  1,500-file / 30%-dupes candidate comparison (raw JSON, 3 reps, all restores verified): cold
  dedup/parallel and restore are slower than copy/tar on Windows/NTFS; incremental warm snapshot
  beats copy but not tar. T11 profiling on a 20k-file Linux container dataset showed pathlib
  Path construction and repeated per-file `mkdir` dominating (hashing 2.2%/5.1%); caching
  directories and using string paths in the hot path cut cProfile elapsed by about 2x
  (snapshot 3.79→1.84 s, restore 3.42→1.69 s) with identical fail-closed checks; packing was
  excluded from profile evidence. The full 20k/50k × dupes 0/30/70% matrix (5 reps, Linux
  container) shows `tar` as the fastest baseline on snapshot and restore; `incremental_warm`
  snapshot is ~31–35% faster than copy but slower than tar; cold CAS/restore and parallel
  threads are slower than copy/tar; dedup bytes equal unique content (70.5% less than copy at
  70% dupes/50k). The >=40–60% target is not met and no speedup is claimed; CAS is retained for
  integrity, deterministic manifests and dedup bytes.

## Trade-offs and open limitations

- The sandbox is Docker container isolation on one host; the daemon is trusted and no
  container-escape audit, gVisor or microVM boundary is claimed.
- There is no attempt-token fencing yet: completion guards `status`, `row_version` and `attempt`,
  and stale recovery is a primitive without chaos measurement (M3).
- The blob store, fail-closed restore, fixture/property suite and optimisation candidates
  (single-pass ingest, parallel jobs, incremental warm, parallel/direct-staging restore) are
  implemented and unit-tested, profiled with pathlib/mkdir hotspots fixed (~2x cProfile
  improvement on 20k container files), measured in the full 20k–50k matrix, and wired into the
  M1 worker/API behind `RUNNER=sandbox` with per-attempt workspace restore before and snapshot
  after (manifest ref in `runs.output.workspace_out`). M2 gate passed (14/14 tasks, 9/9
  checks); no speedup is claimed.
- The platform is not production-ready: no auth, triggers, observability, tool governance,
  console or high availability yet.

## Next

Continue with M3 triggers, observability and crash recovery (migration/trigger keys, scheduler
loop, lease-token fencing/reaper, OTel/Prometheus/JSON logs, load/chaos reports).
