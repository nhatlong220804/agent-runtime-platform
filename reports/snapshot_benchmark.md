# snapshot_benchmark

| Field | Value |
|---|---|
| Report | `snapshot_benchmark` |
| Milestone | M2 — snapshot/restore benchmark, profiling and candidate comparison |
| Status | complete (M2-T12) — full 20k/50k × dupes 0/30/70% matrix measured; profile-driven fix and losses recorded |
| Date | 2026-12-20 |
| Commit | M2-T12 commit on `main` (see `git log`) |
| Environment | Benchmark container: `python:3.12-slim` (Python 3.12.16), Linux `6.18.58.1-microsoft-standard-WSL2` x86_64, 16 logical CPUs, overlayfs inside Docker Desktop 4.103.0 / Engine 29.10.2 WSL2 VM (16 CPUs / 15.54 GiB VM RAM); host Windows 11 Pro, i5-13400F, 31.8 GiB host RAM, NVMe SSD (`reports/m2-environment.md`). Dataset, store and work dirs lived inside the container overlayfs (`/tmp`), raw JSON was written through the `/repo` bind mount. |
| Reproduce | `docker run --rm -v "$PWD:/repo" -e PYTHONPATH=/repo/src -w /repo python:3.12-slim python /repo/scripts/run_bench_matrix.py --sizes 20000,50000 --dupes 0,0.3,0.7 --seed 42 --repetitions 5 --warmup 1 --jobs 2 --verify first --dataset-root /tmp/bench-datasets --out-dir /repo/reports/local/bench-matrix` (also run one size/dupe subset per container to stay within per-command limits; all combos used the same command flags) |
| Raw data | `reports/local/bench-matrix/bench-{20000,50000}-dupes-{0,30,70}.json` (git-ignored local artifacts, retained on the benchmark host; plus T09 host pilot `reports/local/t09-candidates-1500-30.json` and profile artifacts under `reports/local/profile-20k-*`) |

## 1. Measured

### Dataset and protocol

| Item | Value |
|---|---|
| Generator | `scripts/gen_workspace.py` (deterministic by seed; unit tests assert identical manifests for same seed) |
| Matrix | 20,000 and 50,000 files × duplicate ratios 0% / 30% / 70% |
| Seed | 42 for every combo |
| Size classes (generator spec) | small 85% (64–512 B), medium 12% (1–8 KiB), large 2.5% (16–64 KiB), xlarge 0.5% (256–512 KiB) |
| Harness | `scripts/bench_workspace.py` driven by `scripts/run_bench_matrix.py` |
| Methods | `copy` (`shutil.copytree` baseline), `tar` (tar archive baseline), `dedup_seq` (single-pass CAS, jobs=1), `dedup_parallel` (CAS with jobs=2 chunked workers), `incremental_warm` (warm store, present-blob check, jobs=1 to isolate incremental) |
| Warm-up / timed reps | 1 warm-up round excluded + **5 timed repetitions** per method per combo |
| Order | methods shuffled per round with fixed `order_seed=7` |
| Cache state | OS page cache warm after dataset generation/warm-up; fresh **cold** store per timed snapshot for copy/tar/dedup candidates; **warm** pre-populated store for `incremental_warm` |
| Verification cadence | `verify first` (disclosed): every method's warm-up restore **before timed rounds** plus its first timed restore was compared byte/type/symlink-equivalent to source (10 verified restores per combo; every method verified; raw JSON records `verify=first`, `verified_timed_reps_per_method=1` and `protocol_warning` because our strict full-protocol check requires `verify=every`). Later timed reps ran the same code path without re-fingerprinting to keep matrix runtime bounded (~16 min container wall time). |
| Dataset stats note | Raw JSON records `argument.files/dupes/seed`, dataset path, and re-derived `files/total_bytes/unique_blobs/unique_bytes/dedup_ratio`; dataset was regenerated inside each container (`/tmp`) and is reproducible with the seed command; size-class counts are the generator spec above. |

### Full matrix — p50 / p95 in ms (5 repetitions), stored bytes after snapshot

### 20,000 files — 0% duplicate content

Dataset: 20,000 files, 75,400,358 logical bytes, 20,000 unique blobs, 75,400,358 unique bytes, dedup_ratio 0.0, seed 42; run duration 101.268 s (1 warm-up + 5 timed reps; `verify=first`: 10 verified restores per combo).

| Method | Snapshot p50 / p95 (ms) | Restore p50 / p95 (ms) | Stored bytes |
|---|---|---|---|
| `copy` | 792.7 / 879.9 | 864.0 / 926.6 | 75,400,358 |
| `tar` | 110.8 / 153.5 | 296.7 / 303.6 | 90,398,720 |
| `dedup_seq` | 1,257.2 / 1,320.0 | 1,296.6 / 1,324.2 | 75,400,358 |
| `dedup_parallel` | 2,662.3 / 2,717.5 | 2,612.3 / 2,704.1 | 75,400,358 |
| `incremental_warm` | 515.4 / 532.6 | 1,202.2 / 1,239.3 | reuses existing blobs |

### 20,000 files — 30% duplicate content

Dataset: 20,000 files, 77,319,797 logical bytes, 14,000 unique blobs, 53,628,459 unique bytes, dedup_ratio 0.3, seed 42; run duration 98.004 s (1 warm-up + 5 timed reps; `verify=first`: 10 verified restores per combo).

| Method | Snapshot p50 / p95 (ms) | Restore p50 / p95 (ms) | Stored bytes |
|---|---|---|---|
| `copy` | 782.3 / 820.9 | 874.2 / 918.9 | 77,319,797 |
| `tar` | 110.3 / 113.1 | 300.5 / 304.4 | 92,313,600 |
| `dedup_seq` | 1,176.9 / 1,229.7 | 1,204.0 / 1,240.7 | 53,628,459 |
| `dedup_parallel` | 2,696.0 / 2,827.2 | 2,585.2 / 2,643.2 | 53,628,459 |
| `incremental_warm` | 537.4 / 578.0 | 1,132.1 / 1,185.3 | reuses existing blobs |

### 20,000 files — 70% duplicate content

Dataset: 20,000 files, 86,130,824 logical bytes, 6,000 unique blobs, 26,041,535 unique bytes, dedup_ratio 0.7, seed 42; run duration 92.89 s (1 warm-up + 5 timed reps; `verify=first`: 10 verified restores per combo).

| Method | Snapshot p50 / p95 (ms) | Restore p50 / p95 (ms) | Stored bytes |
|---|---|---|---|
| `copy` | 796.4 / 861.0 | 880.4 / 915.9 | 86,130,824 |
| `tar` | 113.4 / 119.4 | 316.7 / 321.0 | 101,130,240 |
| `dedup_seq` | 1,101.4 / 1,165.2 | 1,096.6 / 1,108.6 | 26,041,535 |
| `dedup_parallel` | 2,505.2 / 2,729.3 | 2,429.8 / 2,497.2 | 26,041,535 |
| `incremental_warm` | 529.4 / 549.5 | 1,045.2 / 1,111.0 | reuses existing blobs |

### 50,000 files — 0% duplicate content

Dataset: 50,000 files, 195,460,323 logical bytes, 50,000 unique blobs, 195,460,323 unique bytes, dedup_ratio 0.0, seed 42; run duration 252.945 s (1 warm-up + 5 timed reps; `verify=first`: 10 verified restores per combo).

| Method | Snapshot p50 / p95 (ms) | Restore p50 / p95 (ms) | Stored bytes |
|---|---|---|---|
| `copy` | 2,027.7 / 2,117.4 | 2,163.9 / 2,230.6 | 195,460,323 |
| `tar` | 274.2 / 285.9 | 795.5 / 817.5 | 232,673,280 |
| `dedup_seq` | 3,117.2 / 3,472.0 | 3,264.5 / 3,550.3 | 195,460,323 |
| `dedup_parallel` | 6,599.0 / 6,811.6 | 6,343.5 / 6,394.0 | 195,460,323 |
| `incremental_warm` | 1,347.1 / 1,385.3 | 3,052.9 / 3,157.3 | reuses existing blobs |

### 50,000 files — 30% duplicate content

Dataset: 50,000 files, 188,333,005 logical bytes, 35,000 unique blobs, 130,933,482 unique bytes, dedup_ratio 0.3, seed 42; run duration 241.859 s (1 warm-up + 5 timed reps; `verify=first`: 10 verified restores per combo).

| Method | Snapshot p50 / p95 (ms) | Restore p50 / p95 (ms) | Stored bytes |
|---|---|---|---|
| `copy` | 2,023.2 / 2,036.6 | 2,200.3 / 2,235.9 | 188,333,005 |
| `tar` | 264.9 / 283.0 | 799.8 / 804.2 | 225,515,520 |
| `dedup_seq` | 3,062.3 / 3,081.4 | 3,043.6 / 3,158.5 | 130,933,482 |
| `dedup_parallel` | 6,506.6 / 6,571.9 | 6,007.3 / 6,259.7 | 130,933,482 |
| `incremental_warm` | 1,363.8 / 1,417.8 | 2,864.0 / 2,906.8 | reuses existing blobs |

### 50,000 files — 70% duplicate content

Dataset: 50,000 files, 195,857,617 logical bytes, 15,000 unique blobs, 57,717,563 unique bytes, dedup_ratio 0.7, seed 42; run duration 229.08 s (1 warm-up + 5 timed reps; `verify=first`: 10 verified restores per combo).

| Method | Snapshot p50 / p95 (ms) | Restore p50 / p95 (ms) | Stored bytes |
|---|---|---|---|
| `copy` | 2,001.3 / 2,036.4 | 2,223.2 / 2,314.8 | 195,857,617 |
| `tar` | 267.2 / 270.7 | 792.5 / 820.7 | 233,175,040 |
| `dedup_seq` | 2,867.1 / 2,945.9 | 2,676.1 / 2,737.6 | 57,717,563 |
| `dedup_parallel` | 6,160.5 / 6,213.1 | 5,857.7 / 5,881.5 | 57,717,563 |
| `incremental_warm` | 1,351.5 / 1,369.6 | 2,594.0 / 2,702.2 | reuses existing blobs |

### Summary and where each method loses

- **Fastest baseline overall:** `tar` — snapshot p50 110–113 ms (20k) / 265–274 ms (50k), restore
  297–317 ms (20k) / 792–800 ms (50k), faster than `copy` on both operations. Archive sizes are
  larger than logical bytes (tar headers/block padding): 90.4 MB vs 75.4 MB logical at 20k/0%,
  233.2 MB vs 195.9 MB at 50k/70%.
- **Cold content-addressed candidates lose to both baselines on every combo:** `dedup_seq`
  snapshot 1,101–1,257 ms (20k) / 2,867–3,117 ms (50k) and restore 1,097–1,297 ms / 2,676–3,265 ms
  are slower than `copy` (793–796 ms / 2,001–2,028 ms snapshot; 864–880 ms / 2,164–2,223 ms
  restore) and `tar`. The required per-file open/stat/read/write, fail-closed SHA-256 verification
  and staging-dir swap cost more than baseline file copies on many small files.
- **Parallel threads lose on this Linux/overlayfs container:** `dedup_parallel` (jobs=2 chunked
  workers) is ~2.0–2.5x slower than `dedup_seq` on both snapshot and restore (e.g. 50k/30%:
  6,507/6,007 ms vs 3,062/3,044 ms). On the earlier Windows/NTFS host pilot threads helped
  (GIL-releasing NTFS/Defender I/O); in the Linux container Python GIL/hash + tiny-file
  coordination makes threads a net loss. This is a reported negative result, not hidden.
- **Incremental/warm snapshot is the only candidate that beats a baseline on one operation:**
  `incremental_warm` snapshot p50 515–537 ms (20k) / 1,347–1,364 ms (50k) vs `copy` 782–796 ms /
  2,001–2,023 ms — **~31–35% faster than naive copy** (20k: 32.6–35.0%; 50k: 32.6–33.6%). It still
  misses the >=40–60% target and is ~4–5x slower than `tar`, and its restore (1,045–1,202 ms 20k /
  2,594–3,053 ms 50k) is slower than copy/tar because restore still rewrites and verifies every
  file. Warm snapshot still hashes every source file (only blob writes are skipped).
- **Dedup byte savings are real and scale with duplicate ratio:** stored bytes equal unique content:
  20k/0% 75,400,358 B (=copy), 20k/30% 53,628,459 B vs copy 77,319,797 B, 20k/70% 26,041,535 B vs
  copy 86,130,824 B; 50k/0% 195,460,323 B, 50k/30% 130,933,482 B vs 188,333,005 B, 50k/70%
  57,717,563 B vs 195,857,617 B (70.5% fewer bytes than copy at 70% dupes; 30.5% fewer at 30%).
- **No >=40–60% speedup claim:** no candidate beats `tar` on any operation or `copy` on restore;
  `incremental_warm` snapshot beats `copy` by ~31–35% (below target) and loses to `tar`; cold
  `dedup_*` loses to both baselines. Content addressing is retained for integrity, deterministic
  manifests and dedup/byte savings, not claimed as a speedup.

### T09 host-side pilot (kept separate; different environment)

Earlier 1,500 files / 30% dupes / 3 reps pilot on the Windows host NTFS (`reports/local/t09-candidates-1500-30.json`,
raw JSON): `copy` 709.7/655.8 ms, `tar` 126.2/427.9 ms, `dedup_seq` 1,999.0/5,540.6 ms,
`dedup_parallel` 988.0/3,411.8 ms, `incremental_warm` 437.5/1,698.4 ms (snapshot/restore p50),
all 3/3 restores verified. Not mixed with the container matrix numbers above.

## 1a. Profiling and profile-driven change (M2-T11)

Environment: same Linux `python:3.12-slim` container (Python 3.12.16, overlayfs, 16 CPUs), dataset
**20,000 files, 30% dupes, seed 42** (14,000 unique blobs, 77,319,797 logical bytes / 53,628,459
unique bytes), selected shared path `snapshot_workspace`/`restore_workspace` with `jobs=1`.
cProfile wraps only the target operation; dataset generation/preparation is outside the profiled
region. py-spy 0.4.4 sampled at 500 Hz after the change with dataset pre-generated outside the
sampled process.

```bash
# cProfile (container)
docker run --rm -v "$PWD:/repo" -e PYTHONPATH=/repo/src -w /repo python:3.12-slim sh -c \
  "python /repo/scripts/profile_workspace.py --operation snapshot --files 20000 --dupes 0.3 \
     --seed 42 --dataset-dir /tmp/prof-ds --store-dir /tmp/prof-work/store \
     --dest /tmp/prof-work/restored --jobs 1 \
     --cprofile-out /repo/reports/local/profile-20k-snapshot-after.prof && \
   python /repo/scripts/profile_workspace.py --operation restore --source /tmp/prof-ds \
     --store-dir /tmp/prof-work/store --dest /tmp/prof-work/restored --jobs 1 \
     --cprofile-out /repo/reports/local/profile-20k-restore-after.prof"
# py-spy (container): pip install py-spy && py-spy record --rate 500 --format raw --output ... -- \
#   python scripts/profile_workspace.py --operation snapshot|restore --source /tmp/prof-ds ...
```

Before the change (cProfile, 20,000 files):

| Run | cProfile elapsed | Calls | Top cumulative functions | Top self-time functions | hashlib share |
|---|---|---|---|---|---|
| snapshot | **3.793 s** | 5,283,998 | `ingest_file` 90.8%, pathlib `__fspath__` 27.3%, `open` 21.9%, `drive` 20.4%, `stat` 16.1% | `_io.open` 10.3%, `posix.stat` 6.1%, `ingest_file` 5.4%, pathlib `_parse_path` 5.0%, pathlib `__init__` 4.0% | 2.2% |
| restore | **3.423 s** | 5,665,571 | `_write_restored_file` 60.5%, `read_verified` 25.8%, pathlib `__fspath__` 23.8%, pathlib `open` 21.6%, `stat` 19.6% | `_io.open` 12.9%, `_io` `__exit__` 5.7%, pathlib `_parse_path` 5.4%, `posixpath.join` 4.6%, `posix.stat` 4.1% | 5.1% |

What the profile pointed to: **path construction and repeated `mkdir` calls**, not hashing or
packing (`ingest_file` called `tmp_dir.mkdir` 20,000 times + shard `mkdir` 14,000 times; restore
called `parent.mkdir` 20,000 times and built `Path` objects for every open/stat).

What changed (M2-T11): `BlobStore.ingest_file` creates temp dir once, creates each of the 256
shard dirs once (cached set), uses a per-process temp-name counter and `os.path` strings for the
hot path; `verify`/`read_verified`/`has_blob` use a cached string blob path + builtin
`open`/`os.path.isfile`; `restore_workspace` pre-creates each unique parent directory once and
`_write_restored_file` uses string paths/builtin open for blob read, staging write and post-write
read-back verification. Fail-closed size/SHA-256 checks unchanged. M2-T12 additionally chunks
parallel workers into ≤`jobs` tasks (deterministic partition) instead of one future per file.

After the change (same container, same 20,000-file dataset, same cProfile setup):

| Run | cProfile elapsed | Calls | Top cumulative functions | Top self-time functions | hashlib share |
|---|---|---|---|---|---|
| snapshot | **1.839 s** (2.06x faster) | 1,758,280 | `ingest_file` 82.8%, `_io.open` 15.5%, pathlib `__fspath__` 12.5%, `scan_tree` 10.1%, `visit` 10.1% | `_io.open` 15.5%, `ingest_file` 8.0%, `posix.stat` 7.6%, `_io` `__exit__` 7.2%, `posix.replace` 5.9%, `read` 4.4% | 4.2% |
| restore | **1.687 s** (2.03x faster) | 1,954,468 | `_write_restored_file` 66.6%, `read_verified` 22.3%, `_io.open` 21.9%, `verify` 15.3%, `from_dict` 10.7% | `_io.open` 21.9%, `_io` `__exit__` 9.8%, `_io` `read` 6.9%, `posixpath.join` 6.7%, `_hashlib.openssl_sha256` 6.0%, `_write_restored_file` 5.4% | 9.4% |

py-spy artifacts (post-change, raw collapsed stacks, local `reports/local/`):
`profile-20k-snapshot-after.pyspy.raw` (**698 samples**) and
`profile-20k-restore-after.pyspy.raw` (**720 samples**). Top leaf frames: snapshot
`BlobStore.ingest_file` read/write/open line frames (~31% top leaf), `isfile`/`os.replace`/
`scan_tree`; restore `_write_restored_file` write/open/read-back frames (~24% top leaf),
`read_verified`, `verify`, `isfile`, `makedirs`. cProfile artifacts:
`reports/local/profile-20k-snapshot.prof.txt` / `profile-20k-restore.prof.txt` (before) and
`profile-20k-snapshot-after.prof.txt` / `profile-20k-restore-after.prof.txt` (after), plus `.prof`
files (all local/git-ignored).

**Packing decision from profile evidence:** **not implemented/adopted in M2**. Hashing is only
**4.2%** (snapshot) / **9.4%** (restore) cumulative; remaining time is required per-file
open/stat/read/write/replace I/O, manifest validation and post-write integrity verification.
Pathlib/repeated-mkdir removal gave the ~2x win; a packed-blob format would change the
manifest/blob contract without addressing the measured remaining hotspots. Keep as documented
excluded experiment; revisit only if a future metadata-dominated workload justifies a new ADR.

## 2. Worse than expected

- The >=40–60% speedup target vs naive copy was **not met**: `incremental_warm` snapshot is
  ~31–35% faster than copy but slower than tar; cold CAS snapshot/restore and all CAS restore
  paths are slower than copy and tar; `tar` is the fastest baseline on both operations.
- Parallel threads (`dedup_parallel`, jobs=2 chunked) are 2.0–2.5x **slower** than sequential in
  this Linux overlayfs container (GIL/tiny-file coordination), opposite to the earlier Windows
  NTFS host pilot; reported as a workload-dependent loss, not assumed beneficial.
- Full-matrix wall time was substantial (~16 min container, 6 combos; per combo 93–101 s for 20k
  and 229–253 s for 50k); used `--verify first` (warm-up + first timed rep per method verified,
  10 verified restores per combo) to bound runtime and disclosed the cadence; raw JSON records
  `protocol_warning` because the strictest check (`verify=every`) was not used for all timed reps.
- T09 host pilot (1,500 files, 3 reps) and full container matrix have different environments and
  must not be compared numerically across rows; pilot is kept separately.
- Harness lessons: initial wrapper recursion/copy-bytes-before-snapshot bugs fixed in T09; T10
  added warm-up/verify options; T12 run used per-size/dupe container invocations to stay within
  command duration limits; raw JSON keeps `argument.dupes/seed`, re-derived dataset stats, but
  size-class counts are the generator spec (dataset regenerated inside each container `/tmp`).

## 3. Decision

- Keep the content-addressed format (deterministic manifest v1, content-addressed blobs,
  fail-closed restore, stale-attempt guard) for **integrity, dedup byte savings and
  reproducibility**; **do not claim a speedup** on 20k–50k files. If a team needs fastest
  snapshot/restore of opaque workspace bytes, tar currently wins in this environment; CAS wins on
  dedup storage bytes and verification/integrity.
- Retain the M2-T11 profile-driven path change (cached dirs/string paths, unique parent dirs once)
  and chunked parallel workers; document `dedup_parallel` as losing on Linux overlayfs at these
  sizes. `incremental_warm` (jobs=1) is the only partial win (~31–35% faster snapshot than copy,
  below target and slower than tar); its restore remains full-write.
- `packing` stays excluded from M2 based on profile evidence (hashing 4.2%/9.4%); revisit only if
  a 50k metadata-dominated workload triggers an ADR/format change.
- Keep generator/harness/profile commands documented above; raw JSON retained locally; no
  unmeasured performance claim in README beyond this report's numbers and losses.

## 4. Next

1. M2-T13 — wire `RUNNER=sandbox` into the M1 worker/API lifecycle with workspace restore before
   run and snapshot after (manifest stored on run); keep M1 integration suite green under sandbox
   runner.
2. M2-T14 — accept ADR 002/003, finish Spec vs reality, update reports index and close the M2 gate.
3. After M2 gate: M3 triggers/observability/recovery, carrying forward the container start-time
   measurement (cold start was **not measured** in this report; only a benchmark was run).

## 5. Limitations

- Benchmark ran inside a Linux container (overlayfs, WSL2 VM, 16 CPUs) on a single host; numbers
  do not generalise to other hardware/filesystems or to the Windows host NTFS (where the smaller
  T09 pilot ran separately). OS page cache is warm after warm-up (not a cold-cache benchmark).
- Verification cadence was `verify first` for the full matrix (warm-up + first timed rep per
  method; 10 verified restores per combo), not `verify every` for all 5 timed reps; raw JSON
  records this cadence and `protocol_warning`. No failing restore was observed in the verified
  samples; all 6 combos reported `all_restores_byte_equivalent=true`.
- No peak RSS or per-method CPU-time field is recorded in the raw JSON; wall-clock p50/p95 and
  bytes stored are recorded. `stored_bytes` for `incremental_warm` is not separately recorded
  (it reuses the prepared store; equal to dedup unique bytes).
- No packing candidate was run (excluded by profile); no GPU/remote-store comparisons; no
  multi-host or CI-runner performance claims.

## 6. Gate checklist (from milestone doc)

- [x] reports/m2-environment.md recorded before benchmark work — complete (`reports/m2-environment.md`)
- [x] >= 20,000 files in the full benchmark; raw data retained — 20k and 50k × dupes 0/30/70% raw JSON under `reports/local/bench-matrix/`
- [x] copy and tar baselines compared fairly (same data, cache conditions, hardware) — same per-combo dataset/randomised order/env, baselines alongside candidates in every table
- [x] profiling points to optimised hot path; no intuition-only optimisation — M2-T11 cProfile + py-spy found pathlib/repeated-mkdir hotspots; fixed for ~2.06x snapshot / ~2.03x restore; packing excluded from profile evidence
- [x] conclusion includes workloads where the selected approach is not better — §1 summary/§2 list cold CAS, parallel, restore and >=40–60% target misses; tar fastest baseline
- [x] manifest determinism / restore hash-equivalence verified before timing counts — generator determinism unit tests + warm-up/first-rep byte-equivalent verification per method in every combo (raw JSON records cadence)
