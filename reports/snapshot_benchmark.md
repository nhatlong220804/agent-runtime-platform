# snapshot_benchmark

| Field | Value |
|---|---|
| Report | `snapshot_benchmark` |
| Milestone | M2 — snapshot/restore candidate comparison + benchmark |
| Status | in progress — pilot comparison measured (M2-T09); generator/harness + full-matrix commands ready (M2-T10); full 20k–50k matrix run, profiling and final report pending (M2-T11..T12) |
| Date | 2026-12-17 |
| Commit | M2-T09 commit on `main` (see `git log`) |
| Environment | Windows 11 Pro host (`SUBIN`), Python 3.12.10, 16 logical CPUs visible, NTFS NVMe; Docker Desktop environment record in `reports/m2-environment.md` (benchmark ran host-side, not inside a container) |
| Reproduce | `python scripts/gen_workspace.py --out reports/local/t09-dataset-1500-30 --files 1500 --dupes 0.3 --seed 42` then `python scripts/bench_workspace.py --source reports/local/t09-dataset-1500-30 --repetitions 3 --jobs 4 --out reports/local/t09-candidates-1500-30.json` |
| Raw data | `reports/local/t09-candidates-1500-30.json` (git-ignored local artifact, kept on the benchmark host) |

> This is a **pilot** comparison from M2-T09, not the final benchmark claim. It uses 1,500 files
> at 30% duplicate content and 3 timed repetitions after 1 warm-up, whereas the full benchmark
> protocol requires 20,000 and 50,000 files across duplicate ratios 0% / 30% / 70% with >= 5
> repetitions (M2-T10..T12). No speedup target is claimed yet.

## 1. Measured

### Dataset and protocol

| Item | Value |
|---|---|
| Generator | `scripts/gen_workspace.py` (deterministic by seed) |
| Files | 1,500 (`file-000000.bin` …) across nested `dNN/sN` directories |
| Duplicate ratio target / actual | 0.30 / 0.30 (unique blobs 1,050 of 1,500) |
| Logical bytes | 11,046,986 B (~11.05 MB) |
| Unique content bytes | 7,911,617 B (~7.91 MB) |
| Seed | 42 |
| Size classes (generator spec) | small 85% (64–512 B), medium 12% (1–8 KiB), large 2.5% (16–64 KiB), xlarge 0.5% (256–512 KiB) |
| Harness | `scripts/bench_workspace.py` |
| Warm-up / timed reps | 1 warm-up round excluded, 3 timed repetitions |
| Jobs for parallel candidates | 4 |
| `tar` binary | `C:\Windows\system32\tar.exe` (bsdtar) |
| Cache state | OS page cache **warm** after dataset generation and warm-up; store state **cold** (fresh store per repetition) for copy/tar/dedup candidates; **warm** pre-populated store for `incremental_warm` |
| Order | methods shuffled per round with fixed `order_seed=7` |
| Verification | every restore compared byte/type/symlink-equivalent to source before timing counts: **3/3 reps per method verified**, `all_restores_byte_equivalent=true` |

### Pilot results — p50 / p95 in ms (3 repetitions), stored bytes after snapshot

| Method | Snapshot p50 / p95 | Restore p50 / p95 | Stored bytes | Verified reps | Notes |
|---|---|---|---|---|---|
| `copy` (naive `shutil.copytree` baseline) | 709.736 / 712.150 | 655.833 / 661.497 | 11,046,986 | 3 | writes full logical bytes |
| `tar` (archive baseline) | 126.212 / 138.919 | 427.851 / 484.926 | 12,172,288 | 3 | fastest snapshot in pilot; archive includes tar overhead |
| `dedup_seq` (single-pass streaming CAS, jobs=1) | 1,999.004 / 2,020.103 | 5,540.594 / 5,554.533 | 7,911,617 | 3 | cold store; writes only unique blobs after hashing; verify-on-read + post-write check |
| `dedup_parallel` (same with jobs=4) | 987.967 / 994.928 | 3,411.840 / 3,416.481 | 7,911,617 | 3 | ~2.0x faster snapshot and ~1.6x faster restore than sequential on this host |
| `incremental_warm` (warm store, present-blob check, jobs=4) | 437.484 / 451.734 | 1,698.442 / 1,714.833 | reuses existing blobs (no new blob bytes) | 3 | snapshot is **~4.6x faster than cold dedup_seq** and **~38% faster than copy**, but still slower than `tar` |

- Storage on duplicated content: `dedup_*` stored **7,911,617 B** vs `copy` 11,046,986 B
  (~28.4% fewer bytes at 30% dupes; `unique_bytes / total_bytes`), while `tar` stored
  12,172,288 B (archive overhead).
- **No speedup target is claimed**: the cold CAS candidates are slower than both baselines on
  this Windows/NTFS pilot; `incremental_warm` beats `copy` on snapshot (p50) but not `tar`, and
  restores are verification-heavy and slower than both baselines. These are the workloads where
  the current CAS approach is **not** faster.
- Excluded at this stage: `packing` was not implemented before profiling; the decision is
  deferred to M2-T11 profile evidence (ADR 002 / design 002 open question). It is recorded under
  `failed_or_excluded` in the raw JSON.

## Benchmark commands (M2-T10)

The generator is deterministic by seed (unit tests assert identical manifests for the same
seed) and supports any size/duplicate ratio; the harness defaults to 5 timed repetitions after
1 warm-up round and records the protocol warning if run with fewer repetitions or without
`--verify every`. Full matrix (20k/50k × dupes 0/30/70%, seed 42, >=5 reps) — **not run yet**
at M2-T10; raw JSON and report numbers will be added in M2-T12:

```bash
# Host-side (Windows/Linux) — 6 combinations, raw JSON under reports/local/bench-matrix/
python scripts/run_bench_matrix.py --sizes 20000,50000 --dupes 0,0.3,0.7 \
  --seed 42 --repetitions 5 --warmup 1 --jobs 4 --verify every \
  --out-dir reports/local/bench-matrix --dataset-root reports/local/datasets

# Single dataset / candidate comparison
python scripts/gen_workspace.py --out reports/local/datasets/ds-20000-dupes-30 \
  --files 20000 --dupes 0.3 --seed 42
python scripts/bench_workspace.py --source reports/local/datasets/ds-20000-dupes-30 \
  --repetitions 5 --warmup 1 --jobs 4 --verify every \
  --out reports/local/bench-20000-dupes-30.json

# Container-side full matrix (Linux overlayfs inside Docker Desktop WSL2; keeps dataset/work
# inside the container filesystem so host NTFS overhead is not measured; raw JSON written
# through the /repo bind mount). Tested smoke: `--files 300/1500 --repetitions 1`.
docker run --rm -v "$PWD:/repo" -e PYTHONPATH=/repo/src -w /repo python:3.12-slim \
  python /repo/scripts/run_bench_matrix.py --sizes 20000,50000 --dupes 0,0.3,0.7 \
  --seed 42 --repetitions 5 --warmup 1 --jobs 4 --verify first \
  --dataset-root /tmp/bench-datasets --out-dir /repo/reports/local/bench-matrix
```

Container environment (recorded for the full-matrix run): Linux `6.18.58.1-microsoft-standard-WSL2`
x86_64, Python 3.12.16, 16 logical CPUs, overlayfs inside the Docker Desktop 4.103.0 / Engine
29.10.2 WSL2 VM (16 CPUs / 15.54 GiB RAM visible to the VM), `python:3.12-slim` image; full
host/Docker details in `reports/m2-environment.md`.

## 2. Worse than expected

- Cold content-addressed snapshot/restore is **much slower** than `copy`/`tar` at 1,500 files on
  this Windows host (per-file Python open/hash/temp+replace/verify/read-back operations and
  NTFS overhead dominate the 11 MB dataset). Parallel jobs help (~2x snapshot, ~1.6x restore) but
  do not close the gap.
- The initial restore implementation created a temp file per restored file and `os.replace`d it
  inside the staging directory, then verified by reading back; this was extremely slow on NTFS
  and was simplified to direct writes into the private staging directory (atomic publish at the
  directory level) while keeping blob-on-read and written-file hash verification. This is recorded
  in design 002 Spec vs reality.
- A parallel restore smoke run failed intermittently at the final `os.replace(staging, dest)`
  with Windows `PermissionError: [WinError 5]` (freshly written files still being scanned by the
  OS/antivirus/indexer). Fixed with a bounded retry/backoff around the final swap (BUG-011).
- `incremental_warm` still hashes every source file to build the deterministic manifest; it only
  avoids rewriting existing blobs (present-blob check). This costs ~437 ms at 1,500 files and is
  why it cannot beat `tar` yet.
- Harness first draft had wrapper recursion, measured copy `stored_bytes` before snapshot, and
  lost dataset stats when reusing `--source`; all fixed before the recorded raw JSON run.
- The 1,500-file pilot took **109.7 s** with 1 warm-up + 3 reps and 5 methods including full tree
  verification each rep. A full 20k/50k × 3 dupes matrix with >= 5 reps will need harness
  efficiency decisions (verification cadence, disk cleanup, per-run duration) before the M2-T10
  full run; that is a known next-step concern, not hidden.

## 3. Decision

- Keep the content-addressed format (dedup, integrity, deterministic manifest) and the
  correctness guarantees; **do not claim a speedup yet**. The full M2-T10..T12 matrix must measure
  20k/50k × dupes 0/30/70 with >= 5 reps, record p50/p95, peak/CPU where practical, profile the
  selected path (cProfile + py-spy), and report workloads where it loses.
- Retain the candidates measured here: `copy`, `tar`, `dedup_seq`, `dedup_parallel`,
  `incremental_warm` (parallel jobs for warm hash/missing-copy and restore). Add a combined
  selected candidate only if the full matrix/profile justifies it; decide `packing` from profile
  evidence, not intuition.
- Use direct staging writes for restore (no per-file temp+replace) with blob read verification,
  written-file verification and atomic staging-directory swap; document this in design 002 Spec vs
  reality.
- Keep the generator deterministic by seed (tests assert identical manifests for the same seed)
  and record dataset stats inside every raw JSON for future runs.

## 4. Next

1. M2-T11 — profile the selected path with cProfile and py-spy on the selected dataset; record
   hot functions and share; decide packing based on that profile.
2. M2-T12 — run the full 20k/50k × dupes 0/30/70% matrix with the documented commands (>=5 reps,
   warm-up, raw JSON retained; use `--verify first` only if disclosed and still verify each method
   at warm-up/first timed rep) and complete this report with baseline/candidate tables, p50/p95,
   bytes stored/read, cold/warm labels, losses, hardware line and raw paths.
3. M2-T13 — wire `RUNNER=sandbox` into the worker/API lifecycle.

## 5. Limitations

- Pilot only: 1,500 files, 30% dupes, 3 reps, one host, OS page cache warm, host-side run (not
  inside a container or CI runner). Do not generalise these percentages to 20k–50k files.
- `p95` is computed from 3 samples with linear interpolation; it is indicative only. Full
  benchmark requires >= 5 repetitions.
- Stored bytes for `incremental_warm` is "no new blob bytes" (existing store reused); exact store
  size is `dedup_*` stored bytes.
- No peak RSS or CPU time is recorded in the pilot raw JSON yet; add to the full harness/report.
- No packing candidate was run; no final speedup claim is made.

## 6. Gate checklist (from milestone doc)

- [x] reports/m2-environment.md recorded before benchmark work — complete, local Docker/WSL2 host
- [ ] >= 20,000 files in the full benchmark; raw data retained — pending M2-T10/T12 (pilot 1,500 only)
- [ ] copy and tar baselines compared fairly (same data, cache conditions, hardware) — pilot has
  same dataset/randomised order/warm cache label; full matrix pending
- [ ] profiling points to optimised hot path; no intuition-only optimisation — pending M2-T11
- [ ] conclusion includes workloads where the selected approach is not better — pilot already
  reports losses (cold dedup slower than copy/tar); final conclusion pending
- [x] manifest determinism / restore hash-equivalence verified before timing counts — generator
  determinism unit tests + 3/3 reps per method byte-equivalent verified in raw JSON
