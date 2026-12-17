# M2 — Sandboxed Execution and Workspace Benchmark

| Field | Value |
|---|---|
| Status | in progress — M2-T01..T04 complete (4/14 tasks); sandbox runner, isolation controls + bounded output done |
| Milestone | M2 of 6 |
| Objective | Isolate agent execution and make workspace save/restore both correct and measurably faster |
| Dependencies | M1 acceptance gate passed |
| Design | [002-sandbox-workspace.md](../design/002-sandbox-workspace.md) |
| ADRs | [002-content-addressed-workspace](../adr/002-content-addressed-workspace.md), [003-sandbox-isolation](../adr/003-sandbox-isolation.md) |
| Reports | `reports/m2-environment.md` (complete); `reports/sandbox_security.md` (in progress — isolation/T02 measured); `reports/snapshot_benchmark.md` (not started) |
| Effort | 6-9 focused sessions (environment check first; benchmark last) |

## 1. Why this slice, and which JD project it maps to

This is the closest match to **intern project A** in the NVIDIA JD:

> *"Speed up how agents save and restore their working files: profile the process, find
> bottlenecks, and implement improvements such as batching, incremental or parallel transfer and
> smarter packing, then show a measured speedup on a benchmark with tens of thousands of files."*

The JD's "what we need to see" also names Docker or Kubernetes, and "stand out" names performance
profiling, file systems or storage. The roadmap is explicit that the core exercise is not writing
a file-copy function: it is profiling an agent save/restore path, identifying the actual
bottleneck, comparing baselines on tens of thousands of files, and justifying the optimisation
with correctness and measured speedup.

M2 is the first milestone where an agent is **untrusted** and where the platform manages **state
that outlives one process**. Until this exists, "run status" and "recovery" are talking about a
runner that does nothing.

## 2. Scope

**In scope**

- `SandboxRunner` protocol replacing the M1 `EchoRunner` for packaged workloads; runner selection
  by `RUNNER=echo|sandbox` config.
- Per-run workspace lifecycle; bounded resources; non-root execution; signal and timeout handling.
- Explicit isolation decision covering the danger of Docker socket access; the socket is never
  exposed to agent code.
- Deterministic synthetic workspace generator: configurable file count, duplicate ratio, size
  distribution, nesting, Unicode names, cold/warm cache scenarios.
- Versioned manifest and content-addressed blob format; path safety; integrity verification.
- Baselines: full filesystem copy and tar archive. Candidates: dedup, batching, parallel transfer,
  packaging of small blobs (only if profiling says it matters), incremental/changed-file restore.
- Reproducible benchmark harness and profiler output (`cProfile`, `py-spy`).
- Correctness and security tests that run before any timing run.

**Out of scope**

- Full OCI registry, gVisor/Firecracker production integration, remote object storage.
- Arbitrary host daemon callbacks, opaque proprietary agent packaging.
- Network egress policy beyond `none` (egress allowlists arrive with M4 tool/model calls).
- Claims on hardware that was not benchmarked; performance numbers from CI runners.

## 3. Deliverables

| Deliverable | Path | Done when |
|---|---|---|
| Environment record | `reports/m2-environment.md` | Docker version/daemon/WSL2/cgroup/disk/CPU/RAM recorded before benchmark work |
| Runner protocol + sandbox | `src/agent_platform/sandbox/` | real container runs `EchoRunner`-equivalent workload; exit/timeout/OOM mapped to M1 statuses |
| Workspace store | `src/agent_platform/workspace/` | snapshot/restore/verify library + CLI with manifest tests |
| Dataset generator | `scripts/gen_workspace.py` | deterministic seeded trees: 500, 20k, 50k files; dupes 0/30/70%; documented distributions |
| Benchmark harness | `scripts/bench_workspace.py` | runs copy/tar/dedup/dedup-parallel/incremental variants; raw JSON under `reports/local/`; markdown summary |
| Profile evidence | `reports/snapshot_benchmark.md` + images/text | top hot functions named; the optimisation targets the bottleneck they show |
| Security report | `reports/sandbox_security.md` | container controls asserted from `docker inspect`; path/symlink/corrupt-blob tests pass |
| M1 regression | CI | M1 lifecycle still green with `RUNNER=sandbox` |

## 4. Task breakdown

| ID | Slice | Task | Done when |
|---|---|---|---|
| M2-T01 | S0 Environment | `docker info`; record daemon, storage driver, cgroup v2, CPU/RAM/disk, OS, WSL2 | `reports/m2-environment.md` committed; if Docker missing, the milestone stops and the environment fix is the task |
| M2-T02 | S1 Runner boundary | `SandboxRunner` protocol + `SandboxResult`; worker maps facts to statuses; only worker writes terminal | integration test: success / exit 1 / timeout / OOM / image-missing map correctly, one terminal each |
| M2-T03 | S1 Isolation | Container controls: uid 10001, cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs workspace, pids/mem/cpu/wall limits, network none | `docker inspect` assertions in integration test; documented table in security report |
| M2-T04 | S1 Isolation | Bounded stdout/stderr capture to store key; truncation flag | output cap test |
| M2-T05 | S1 Isolation | Signal + timeout kill path: SIGTERM → grace → SIGKILL; trap-ignoring fixture | `test_timeout_kills_container` |
| M2-T06 | S2 Format | Manifest schema v1: entries sorted, normalised paths, hashes, modes, symlink rule, stats; schema version rejection | manifest determinism test (same tree → identical bytes) |
| M2-T07 | S2 Format | Content-addressed blob store: temp+`os.replace`, hash verify on read, integrity on restore | corrupt/missing blob fails closed test |
| M2-T08 | S2 Correctness | Property/fixture tests: duplicates, empty files/dirs, Unicode/long names, 0-byte, large file, symlink escape, `..`, absolute, stale manifest | all in security/correctness report; 100% restore equivalence |
| M2-T09 | S3 Optimisation | Implement candidates one at a time: dedup → parallel streaming → (packing if profiled) → incremental/warm | each compared against baselines on the same dataset; raw JSON kept |
| M2-T10 | S4 Benchmark | Dataset generator + harness: 20k/50k × dupes 0/30/70%, repetitions ≥5, seed, cache state, warm-up | datasets deterministic by seed; commands documented |
| M2-T11 | S4 Benchmark | Profile the selected path with cProfile + py-spy; record top functions and share; state what changed | profile artifacts referenced in report |
| M2-T12 | S4 Benchmark | Report: baseline table (copy, tar), candidate table, p50/p95, bytes, cold/warm labels, workloads where method loses, hardware | `reports/snapshot_benchmark.md` complete with raw-data paths |
| M2-T13 | S5 Integration | Wire `RUNNER=sandbox` into M1 worker; workspace restore before run, snapshot after; manifest stored on run | M1 integration suite green under sandbox runner |
| M2-T14 | S5 Cleanup | ADR 002/003 accepted; Spec-vs-reality filled; `reports/README.md` rows updated | reviewer can follow from report to raw data |

## 5. Contracts and invariants (summary)

```text
SandboxSpec{run_id, attempt, attempt_token, image(digest), command, workspace_in, limits{wall,mem,cpu,pids,output_bytes}, secret_refs, egress=none}
SandboxResult{exit_code, timed_out, oom_killed, duration_ms, stdout_ref, stderr_ref, workspace_out, error}
ws snapshot --workspace DIR --store DIR --out MANIFEST.json [--jobs N] [--pack]
ws restore  --manifest MANIFEST.json --store DIR --dest DIR [--jobs N] [--verify]
ws verify   --manifest MANIFEST.json --store DIR
```

Invariants: restored paths cannot escape the workspace via `..`, absolute paths or symlinks; a
corrupt manifest or blob fails closed; the workspace store grants no cross-run authorization by
path or hash; agent output, duration, process count, memory and writable paths are bounded; a
privileged Docker socket is never described as a sandbox or exposed to agent content.

## 6. Test matrix

- manifest determinism and schema-version rejection; duplicate content stored once and restored to every path;
- path traversal, symlink escape, absolute paths, malformed manifest rejected with zero writes outside dest;
- corrupt/missing blob fails closed; partial snapshot/retry never creates a successful-looking run;
- concurrent snapshots of identical blobs do not corrupt the store; concurrent restores are safe;
- exit code, timeout (SIGTERM→grace→SIGKILL), OOM and image-missing map to the M1 lifecycle with no duplicate terminal event;
- resource/output limits observed; `docker inspect` asserts every isolation control;
- baseline and optimized implementations restore byte-equivalent trees (hash compare).

## 7. Benchmark protocol

| Dimension | Values |
|---|---|
| File count | 500 smoke; 20,000 and 50,000 full |
| Size distribution | many small files + explicit larger-file sample; the distribution is recorded, not just "mixed" |
| Duplicate content | 0%, 30%, 70% |
| Dataset reuse | cold initial snapshot; warm/incremental second snapshot |
| Methods | naive copy, tar, dedup sequential, dedup + parallel, selected incremental/packing strategy |
| Measures | wall time, p50/p95 across ≥5 repetitions after 1 warm-up, bytes stored/read, peak RSS, CPU time |
| Controls | same dataset copies per method, randomised order, recorded CPU/RAM/disk/filesystem/cache state |
| Verification | every method restores an identical tree before its timings count |
| Honesty | report workloads where the chosen approach is not faster; the ≥40-60% target is a target, not a promise |

## 8. Acceptance gate

- [ ] Docker environment recorded in `reports/m2-environment.md` before benchmark work;
- [ ] chosen isolation mechanism documented with privileged-boundary trade-offs (ADR 003);
- [ ] real runner outputs map correctly to run status and logs;
- [ ] security and integrity tests pass; `docker inspect` shows all controls;
- [ ] >= 20,000 files included in the full benchmark, raw data retained;
- [ ] copy and tar baselines compared fairly (same data, cache conditions, hardware);
- [ ] profiling points to the optimised hot path; no optimisation chosen from intuition alone;
- [ ] conclusion includes workloads where the selected approach is not better;
- [ ] M1 integration still passes with the real runner.

## 9. Evidence to publish

Manifest example; dataset-generation command; baseline and candidate tables; profile output
(top functions + % share); integrity/security test output; container controls list from
`docker inspect`; one failed or excluded experiment; explicit cold-vs-warm labels; hardware line.

## 10. NVIDIA reviewer lens

| They will check | Passing looks like | What fails review |
|---|---|---|
| Is the benchmark fair? | same dataset, same cache conditions, randomised order, hardware stated | copy timed once on cold cache vs dedup on warm cache |
| Does profiling justify the optimisation? | profile names the bottleneck; optimisation targets it | "parallel is faster because threads" with no profile |
| Correctness before speed | hash-equivalence test for every timed method | timings reported while restore still loses files |
| Security boundary honesty | Docker socket acknowledged as privileged; never exposed to agent; controls asserted | calling a socket-mounted container a sandbox |
| Path handling | normaliser + symlink escape tests; corrupt blob fails closed | `os.path.join` on untrusted manifest paths |
| Timeout/OOM mapping | distinct error classes; single terminal event; SIGTERM→grace→SIGKILL tested | timeout and OOM both become `failed` generically |
| Where does it lose? | report names workloads where dedup/packing is slower | only wins reported |
| Reproducibility | commands + seeds + raw JSON under `reports/local/` | numbers typed into markdown with no source |

**Design-review questions:** why can hashing or parallel transfer be slower for some file
distributions; how do you benchmark cold cache without claiming more than the OS permits; what is
trusted in a content hash and what still needs authorisation; how do timeout, heartbeat and
container termination interact; why is Docker socket access itself a security boundary.

## 11. Risks & mitigations

| Risk | Mitigation | Early signal |
|---|---|---|
| Docker unavailable or slow on dev machine | environment record first; if missing, fix environment before benchmark; no benchmark claims from CI runners | `docker info` fails |
| Cache flips make speedup unreproducible | cold and warm reported separately; randomised order; raw samples kept | > 20% swing between repeats |
| Hashing dominates on many small files | profile first; report loss; packing only if measured | sha256 > 50% of snapshot time |
| Store corruption or partial snapshot looks successful | hash verify on read and after write; fail closed | any test accepting truncated file |
| Symlink/Unicode edge cases | normaliser + explicit tests | failing property test |
| Scope creep into registry/S3/gVisor | non-goals list; new service needs ADR | PR mentions MinIO/gVisor/S3 |

## 12. Interview prompts

1. Why can hashing or parallel transfer be slower for some file distributions?
2. How do you benchmark cold cache without claiming more than the operating system permits?
3. What is trusted in a content hash and what still needs authorization?
4. How do timeout, worker heartbeat, and container termination interact?
5. Why is Docker socket access itself a security boundary?

Answer outlines in [`docs/INTERVIEW_PREP.md`](../INTERVIEW_PREP.md) §M2.

## 13. Hand-off to M3

- Does the sandbox need a per-run network policy hook for M4 egress allowlists, or is a proxy
  enough?
- Which attempt-owner fence (M3) must the sandbox honour before/after container start and kill?
- Is the workspace store ready to be queried by the console (read-only) or only via API summaries?
- Capture the exact container start/kill timings for the M3 recovery measurement baseline.
