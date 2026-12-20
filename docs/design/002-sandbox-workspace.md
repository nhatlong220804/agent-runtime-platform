# 002 - Sandboxed Execution and Content-Addressed Workspace

| Field | Value |
|---|---|
| Author | Nguyen Hong Nhat Long |
| Date | 2026-12-17 |
| Status | implemented and verified in M2 — gate passed 2026-12-20 |
| Milestone | [M2](../milestones/M2-sandbox-workspace.md) |
| Related ADRs | [002-content-addressed-workspace](../adr/002-content-addressed-workspace.md), [003-sandbox-isolation](../adr/003-sandbox-isolation.md) |
| Measured results | isolation, output capture, signal path, manifest v1, blob store, fail-closed restore, fixtures and workspace restore/snapshot in `reports/sandbox_security.md`; full 20k/50k × dupes 0/30/70% benchmark + cProfile/py-spy + losses in `reports/snapshot_benchmark.md` — all complete |

## 1. Problem and why now

M1 proves the control plane with an inert `EchoRunner`. That runner executes no untrusted code
and writes no files. Agent working files must save and restore quickly and correctly across
tens of thousands of files, and each agent must run in its own isolated environment.

Two things must be true before any real workload runs on the platform:

1. **Isolation.** A packaged agent runs in a boundary the platform controls. Nothing it does can
   read host secrets, escape its workspace, exhaust the host, or talk to the network except where
   policy allows.
2. **Workspace state.** An agent's working files survive a worker crash and can be handed to a
   different worker. Snapshots and restores are correct first, and only then measured for speed.

This is the M2 slice because a scheduler, an MCP gateway, and a version diff are all meaningless
against an agent whose execution and state are not real.

## 2. Goals / non-goals

- Goal: `SandboxRunner` protocol that replaces `EchoRunner` for packaged workloads and maps exit,
  timeout, OOM and signal outcomes onto the M1 run lifecycle without duplicate terminal events.
- Goal: per-run container isolation with explicit controls: non-root, read-only rootfs where
  supported, temp workspace only, CPU/memory/PID/wall-clock limits, bounded output, no implicit
  credentials, network disabled by default.
- Goal: content-addressed blob store with a versioned, deterministic manifest; snapshot and
  restore are atomic, path-safe and hash-verified.
- Goal: reproducible benchmark harness over 20,000 and 50,000 files comparing naive copy and tar
  against dedup, parallel and incremental variants, with profiling evidence and retained raw data.
- Non-goal: an OCI registry, gVisor/Firecracker/microVM production integration, remote object
  storage, or a claim about hardware that was not benchmarked.
- Non-goal: arbitrary host callbacks or a privileged Docker socket exposed to agent code.
- Non-goal: semantics for non-idempotent external side effects; M2 documents the question and
  leaves reconciliation policy to M4.

## 3. Constraints (hard numbers)

| Constraint | Value | Source |
|---|---|---|
| Local disk | benchmark data sets may reach tens of GB; one dataset at a time | dev machine |
| Local Docker | verified before M2 start: Docker Desktop 4.103.0 / Engine 29.10.2 / WSL2 local (recorded in `reports/m2-environment.md`); M1 began without Docker | CONSTRAINTS.md |
| Dataset scale | 500 smoke, 20,000 and 50,000 files full | ROADMAP target |
| Speedup target | >= 40-60% vs naive copy on 20k+ files (target, not promise) | ROADMAP; actual: incremental_warm snapshot ~31–35% faster than copy, still slower than tar; cold CAS/restore slower — target not met (`reports/snapshot_benchmark.md`) |
| Security posture | no privileged containers, no Docker socket mount, no host binds beyond workspace | SECURITY_BASELINE.md |
| Python | 3.12, stdlib `hashlib`/`os`/`shutil` first, no new dependency without ADR | CONSTRAINTS.md |
| Time box | 1 milestone, slices 1-6 in order; correctness before timing | ../../CONTRIBUTING.md |

## 4. Options considered

| Option | How it works | Why rejected / chosen | Evidence |
|---|---|---|---|
| Subprocess runner with rlimits | `os.setrlimit`, separate uid, no container | weaker boundary: shared host filesystem, shared kernel namespaces, no rootfs control | rejected |
| Docker container per run (chosen) | one container per run, non-root, read-only rootfs, tmpfs workspace | real boundary, standard tooling, inspectable and debuggable | chosen, see ADR 003 |
| Docker socket mounted into container | agent calls the Docker API | rejected: socket = host root; documented as a security boundary, never exposed | ADR 003 |
| gVisor / Firecracker | stronger isolation, VM boundary | out of scope for M2; leaves room for a revisit trigger | ADR 003 revisit trigger |
| Naive copy baseline | `shutil.copytree` into new dir | correctness reference and the baseline the benchmark compares against | benchmark baseline |
| tar archive baseline | `tar` create/extract | second baseline, cheap to run, common in agent sandboxes | benchmark baseline |
| Content-addressed store (chosen) | blob = SHA-256 of content; manifest maps paths to hashes | dedup is free, incremental is a manifest diff, integrity check is natural | ADR 002 |
| Remote object store | S3/MinIO | out of scope, adds a service without a demonstrated failure it solves | ROADMAP non-goal |

## 5. Design

### 5.1 Components

```
worker (M1)
   │  SandboxRunner.run(SandboxSpec)
   ▼
SandboxRunner  ──►  Docker daemon (localhost only, worker process is the only client)
   │                   └─ container: non-root uid 10001, read-only rootfs, tmpfs /work,
   │                      --cap-drop ALL, no-new-privileges, pids/mem/cpu limits,
   │                      network none, wall-clock kill (SIGTERM → grace → SIGKILL)
   │
   ├─ workspace store (content-addressed) ── mounted/copied into container's /work
   │     store/blobs/sha256/ab/<hash>
   │     store/manifests/<run_id>/<attempt>.json
   │
   └─ result mapping: exit_code, status, duration_ms, oom_killed, timed_out,
                      stdout/stderr bounded refs, output manifest ref
```

Ownership boundaries:

- The **worker** owns run ownership and terminal writes (M1 rules unchanged). It never mounts or
  executes agent content itself.
- The **sandbox** owns process isolation and the workload's exit facts. It returns facts; it does
  not write run status.
- The **workspace store** owns blobs and manifests. It is a passive content store with no
  authorization logic: holding a hash is not permission to read (cross-run access is a policy
  question, raised in M4).

### 5.2 Interfaces

```python
class SandboxRunner(Protocol):
    def run(self, spec: SandboxSpec) -> SandboxResult: ...

@dataclass(frozen=True)
class Limits:
    wall_seconds: int = 60          # 1..3600
    memory_mb: int = 512
    cpus: float = 1.0
    pids: int = 128
    output_bytes: int = 64 * 1024  # stdout/stderr cap each

@dataclass(frozen=True)
class SandboxSpec:
    run_id: str
    attempt: int
    attempt_token: str
    image: str                     # pinned digest, never :latest
    command: list[str]
    workspace_in: str | None       # manifest path to restore before start
    limits: Limits
    secret_refs: list[str]         # names only; values injected as read-only files
    egress: EgressPolicy           # `none` only in M2

@dataclass(frozen=True)
class SandboxResult:
    exit_code: int | None
    timed_out: bool
    oom_killed: bool
    duration_ms: int
    stdout_ref: str                # store key, truncated at output_bytes
    stderr_ref: str
    workspace_out: str | None      # manifest path of the final workspace snapshot
    error: str | None              # sandbox_failed | image_missing | daemon_unavailable
```

Workspace CLI (library first, CLI for the harness and manual inspection):

```text
ws snapshot --workspace DIR --store DIR --out MANIFEST.json [--jobs N] [--pack]
ws restore  --manifest MANIFEST.json --store DIR --dest DIR [--jobs N] [--verify]
ws verify   --manifest MANIFEST.json --store DIR
ws bench    --files 20000 --dupes 0.3 --out RAW.json          # harness only, scripts/
```

### 5.3 Data contract

**Manifest** (`schema_version` is mandatory; any unknown version fails closed):

```json
{
  "schema_version": 1,
  "run_id": "uuid",
  "attempt": 1,
  "created_at": "2026-12-17T09:00:00Z",
  "root": "/work",
  "entries": [
    {"path": "data/a.csv", "type": "file", "size": 12345, "mode": "0644",
     "sha256": "hex64"},
    {"path": "out/link", "type": "symlink", "target": "a.csv"},
    {"path": "out/empty", "type": "dir"}
  ],
  "stats": {"files": 20000, "dirs": 300, "symlinks": 2,
            "total_bytes": 123456789, "unique_blobs": 14000,
            "unique_bytes": 98765432, "dedup_ratio": 0.2}
}
```

Rules:

- `entries` are sorted by `path` (byte order) and unique. `path` is relative, `/`-separated,
  normalised, no leading `/`, no `..`, no `.` segments, no empty segment.
- `sha256` is over exact file bytes. `size` is the byte length.
- `mode` is stored as the low 12 permission bits only (no owner/uid/gid semantics).
- `type` is `file | dir | symlink`. Symlink `target` must be relative and must not escape the
  workspace root when resolved; `restore` rejects anything else.
- `dedup_ratio = 1 - unique_blobs / files` when `files > 0`; it is a property of the data set,
  not a claim about performance.
- Blob layout: `store/blobs/sha256/<first2>/<full64>`. Writes go to a temp file in the same
  directory, then `os.replace` (atomic on one filesystem). Restores verify size and hash on read,
  and verify each written file against the manifest after write.
- Manifests are stored under `store/manifests/<run_id>/<attempt>.json` and referenced by path.

### 5.4 Failure modes

| Failure | Detected by | System behavior | User sees | Test |
|---|---|---|---|---|
| Agent exits non-zero | sandbox result | M1 permanent-failure path once, no duplicate terminal event | `failed` with bounded error code | `test_nonzero_exit_maps_to_failed` |
| Wall-clock exceeded | runner timer | SIGTERM, grace, SIGKILL; result `timed_out` | `timed_out` | `test_timeout_kills_container` |
| OOM kill | cgroup event `oom_killed` | `failed` with `error_class=sandbox_oom` (not timeout) | `failed` error class | `test_oom_flag` |
| Output exceeds cap | streaming byte counter | truncate, mark `stdout_truncated` | run still finishes; truncation visible | `test_output_truncated` |
| Image missing | daemon lookup before start | no container started, typed `sandbox_failed`, run retryable per policy | `failed`/retry | `test_image_missing` |
| Docker daemon down | connection error | `sandbox_unavailable`; readiness degraded; no false running state | `503` on ready; run stays queued/failed per policy | `test_daemon_unavailable` |
| Corrupt or missing blob | hash check on restore | fail closed, no partial success, error names the blob | `failed` error class | `test_corrupt_blob_fails_closed` |
| Manifest path escape (`..`, abs, symlink) | path normaliser before any write | reject whole manifest; nothing written outside dest | `failed` | `test_path_traversal_rejected` |
| Unknown manifest version | schema check | reject | typed error | `test_schema_version_rejected` |
| Stale attempt tries to snapshot | attempt token check in store namespace | rejected; no manifest overwrite for a newer attempt | log + event | `test_stale_attempt_cannot_write` |
| Two workers restore identical blobs concurrently | temp file + replace | last writer wins, blob identical by content | none | `test_concurrent_restore_identical` |

## 6. Rollout and rollback

- The runner is selected by configuration `RUNNER=echo|sandbox`. `echo` stays the default until
  M2 tests pass; the switch is a single env change, not a code edit.
- Migration: none required for M1 tables. Optional new columns (`workspace_manifest`) are added
  only when the worker records the output manifest; if added, they ship as a nullable Alembic
  revision with downgrade.
- Rollback: set `RUNNER=echo`, stop workers, revert to the previous image tag. Workspace blobs
  under `store/` are additive and do not need rollback; manifests stay readable by older
  versions or are ignored.
- Feature flags are read at worker start and logged with the run.

## 7. How we will know it works

**Correctness first, timing second.** No timing run may be reported before the correctness suite
passes.

| Metric | Definition | Measured on | Threshold | Where recorded |
|---|---|---|---|---|
| Restore equivalence | restored tree hash-equal to source for all fixtures | random-tree property tests + benchmark datasets | 100% | `reports/sandbox_security.md` |
| Path safety | traversal/symlink/absolute/malformed manifest rejected | security fixtures | 100% rejected, zero writes outside dest | same |
| Isolation controls | non-root, cap-drop, no-new-privileges, limits, network none asserted from container inspect | integration test on real Docker | all controls present | same |
| Snapshot wall time | p50/p95 over >= 5 repetitions | 20k and 50k file datasets | reported | `reports/snapshot_benchmark.md` |
| Restore wall time | p50/p95 | same | reported | same |
| Speedup vs naive copy | (copy_p50 - method_p50) / copy_p50 | same dataset, cache and hardware | >= 40-60% target; report actual | same |
| Speedup vs tar | same, tar baseline | same | report actual | same |
| Profiling | top hot functions and their share | cProfile + py-spy on the selected dataset | names the bottleneck the optimisation targets | report appendix |

Benchmark rules (details in ADR 002 and `M2-sandbox-workspace.md`): one variable at a time, same
data copies per method, randomised method order, >= 5 repetitions after one warm-up, record CPU /
RAM / disk / filesystem / cache state, keep raw samples as JSON under `reports/local/`, and name
any workload where the winning method is not faster.

## 8. Risks

| Risk | Likelihood | Impact | Mitigation | Early signal |
|---|---|---|---|---|
| Docker unavailable or slow on dev machine | medium | blocks integration + benchmark | check at M2 start; fall back to CI runner or local WSL2; record exact environment | `docker info` fails |
| Cache state makes speedup unreproducible | high | credibility of the headline number | document cache state, report cold and warm separately, retain raw data | numbers swing > 20% between runs |
| Hashing dominates for many small files | medium | dedup looks slower than copy | profile first; report where it loses; consider packing only if measured | profile shows sha256 > 50% |
| Corrupt store or partial snapshot reports success | low | correctness/security | hash verify on read and after write; fail closed; integrity tests | any test that accepts a truncated file |
| Symlink / Unicode name edge cases | medium | path escape or data loss | normalise paths, reject escaping symlinks, test Unicode + long names | failing property test |
| Scope creep into registry/remote storage | medium | milestone slips | non-goals above; new service requires ADR | PR mentions S3/MinIO/gVisor |
| Worker writes terminal twice when sandbox itself fails | low | contradicts M1 invariant | sandbox returns facts only; worker keeps single terminal writer | duplicate terminal event test |

## 9. Open questions

- [ ] Is Docker usable on the dev machine at M2 start (version, WSL2, cgroup v2)? Sign-off in
  `reports/m2-environment.md` before benchmark work.
- [ ] Which grace period between SIGTERM and SIGKILL? Start at 5 s; verify with a trap-ignoring
  fixture before choosing.
- [ ] Does the packed-blob option beat plain CAS for 50k small files, or only for transfer? Decide
  from the benchmark.
- [ ] Do we need hardlink support in manifests, or is duplicate content enough? Default: no.
- [ ] Should snapshots carry a parent manifest id for incremental restore, or is "blob already
  present in store" enough? Default: present-blob check; parent id only if a workload proves it
  necessary.

## 10. Spec vs reality

Partially filled after M2-T01..T06; remaining rows are added as the workspace store and
benchmark land (M2-T14).

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| Manifest entries list files, dirs and symlinks; sample shows an empty dir | Builder lists every directory (including parents of files) in sorted byte order | Tests assert directory entries and `stats.dirs` matches | 002 |
| Symlink target must be relative and stay inside root | `..` that resolves to the workspace root itself is also rejected as ambiguous | Reject targets resolving to `.` or `..` | 002 |
| Output refs are store keys | Output keys remain plain store paths under `STORE_DIR/outputs/<run>/<attempt>/`; the CAS blob store keys workspace file content under `STORE_DIR/blobs/sha256/<first2>/<full64>` | Bounded capture and truncation flags implemented; workspace blobs implemented in M2-T07 | 002 |
| Concurrent identical blob writes are safe via temp file + replace | On Windows two threads can race `os.replace` with a sharing violation; the store serializes writes per digest in-process and verifies the winner's blob on conflict | Per-digest lock plus verify-existing fallback; manifest save refuses to overwrite different bytes | 002 |
| Stale attempt tries to snapshot | `save_manifest` rejects any write when a manifest for a higher attempt of the same run already exists; same-path differing bytes are rejected too | Higher-attempt scan in `BlobStore.save_manifest`; test asserts no overwrite and no stale file | 002 |
| Restore writes are verified after write; staging directory is private until the atomic swap | Restore writes staging files directly (no per-file temp + `os.replace`) and keeps blob-on-read verification, post-write size/hash verification, and final staging-directory swap; failure removes staging | Direct staging writes avoided heavy NTFS temp+replace overhead in T09 pilot; `test_restore_write_failure_cleans_staging_without_partial_dest` still covers failure cleanup | 002 |
| Parallel restore final staging rename | Windows can transiently deny `os.replace(staging, dest)` with `PermissionError` while freshly written files are scanned; retry final swap with bounded backoff | BUG-011; `test_restore_retries_transient_permission_error_on_final_swap` | 002 |
| Incremental snapshot: parent manifest id or present-blob check? | `snapshot_workspace(incremental=True)` hashes files and reuses blobs already present in the store (presence check; no rewrite); integrity is verified on read/restore | Default per open question; pilot `incremental_warm` 437 ms vs cold `dedup_seq` 1,999 ms at 1,500 files | 002 |
| Packing only if profiling shows it matters | Not implemented; T11 profile (20k files container) shows hashing only 4.2%/9.4% while per-file open/stat/read/write/verify dominates; pathlib/repeated-mkdir fix gave ~2x instead. Packing stays excluded, revisit only if the 50k matrix shows metadata dominating | Recorded under `failed_or_excluded`; profile artifacts in `reports/snapshot_benchmark.md` | 002 |
| Hot path avoids per-file pathlib construction and repeated mkdir | T11 cProfile found per-file `tmp_dir.mkdir`/`parent.mkdir` and Path construction dominating; changed to cached dirs/string paths in `BlobStore.ingest_file`/`verify`/`read_verified` and restore, preserving fail-closed hash checks | cProfile 20k container: snapshot 3.793→1.839 s, restore 3.423→1.687 s; tests unchanged | 002 |
| Workspace mount is tmpfs per isolation table | M2-T13 needs workspace files to survive container exit for post-run snapshot: `/work` is a per-attempt bind mount of a dedicated host directory under `STORE_DIR/tmp/ws-<run>-<attempt>-*` (only host path exposed; cleaned after snapshot; no Docker socket/other binds); pre/post ownership helper on Linux | Isolation inspect test updated; escaping symlink snapshot fails closed (`sandbox_failed`) | 003 |
| Manifest column `workspace_manifest` optional migration | Manifest ref stored in `runs.output.workspace_out` (`manifests/<run_id>/<attempt>.json`); no schema migration needed in M2 | Worker success output carries workspace_out; API exposes output; nullable column deferred until a query/filter need exists | 002 |
| Target >= 40–60% speedup vs naive copy on 20k+ files | Full matrix 20k/50k × dupes 0/30/70%, 5 reps in Linux container: tar fastest baseline; incremental_warm snapshot ~31–35% faster than copy but ~4–5x slower than tar; cold dedup/parallel and all CAS restore paths slower than copy/tar; parallel threads lose on Linux overlayfs; dedup bytes = unique (70.5% less than copy at 70% dupes/50k) | Speedup target not met and no speedup claimed; CAS retained for integrity/dedup/manifest determinism; profile-driven path fix kept (~2x); packing excluded; full numbers/losses in `reports/snapshot_benchmark.md` | 002 |
| Wall-clock kill uses SIGTERM, grace, SIGKILL | `grace_seconds` defaults to 5.0 s on the runner; cooperative agents exit on SIGTERM before the grace expires | Signal tests cover handler exit (143) and trap-ignoring fixture (137 after grace) | 003 |
| Local Docker verified before M2 | Docker Desktop 4.103.0 (WSL2, cgroup v2, overlayfs) installed and recorded; real-symlink unit test skips on a Windows user without symlink permission and runs in CI Linux | `reports/m2-environment.md`, CI | 003 |
