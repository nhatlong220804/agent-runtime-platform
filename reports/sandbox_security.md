# sandbox_security

| Field | Value |
|---|---|
| Report | `sandbox_security` |
| Milestone | M2 — Sandbox isolation + integrity |
| Status | complete — isolation controls, fact mapping, bounded output, signals, manifest v1, blob store/restore, fixture/property suite, workspace restore/snapshot and M1 integration under `RUNNER=sandbox` verified |
| Date | 2026-12-20 |
| Commit | M2-T03 commit on `main` (see `git log`) |
| Environment | Windows 11 Pro host, Docker Desktop 4.103.0 / Engine 29.10.2, WSL2, cgroup v2, overlayfs — full details in `reports/m2-environment.md`; image `python:3.12-slim`; `python:3.12.10` venv for pytest |
| Reproduce | `pytest -m integration tests/integration/test_sandbox_isolation.py tests/integration/test_sandbox_runner.py tests/integration/test_sandbox_signals.py tests/integration/test_sandbox_workspace.py` (Docker daemon + `python:3.12-slim`); `RUNNER=sandbox pytest -m integration tests/integration/test_postgres_repository.py tests/integration/test_redis_rq.py` (PostgreSQL + Redis) |
| Raw data | pytest output; container state captured from `docker inspect` during the running container |

## 1. Measured

### Isolation controls asserted from `docker inspect` (M2-T03)

Test: `tests/integration/test_sandbox_isolation.py::test_isolation_controls_asserted_via_docker_inspect`
(spec limits: wall 30 s, memory 64 MB, cpus 0.5, pids 64, output 1024; container ran `sleep 20` so
the test could inspect it live, then was killed and cleaned up).

| Control | `docker inspect` assertion | Spec value | Observed | Pass? |
|---|---|---|---|---|
| non-root user | `.Config.User` | `10001:10001` | `10001:10001` | yes |
| working dir | `.Config.WorkingDir` | `/work` | `/work` | yes |
| capability drop | `.HostConfig.CapDrop` | `["ALL"]` | `["ALL"]` | yes |
| no new privileges | `.HostConfig.SecurityOpt` | `no-new-privileges` | `no-new-privileges` | yes |
| read-only rootfs | `.HostConfig.ReadonlyRootfs` | `true` | `true` | yes |
| network | `.HostConfig.NetworkMode` | `none` | `none` | yes |
| pids limit | `.HostConfig.PidsLimit` | 64 | 64 | yes |
| memory limit | `.HostConfig.Memory` / `.MemorySwap` | 64 MiB / 64 MiB | 67108864 / 67108864 | yes |
| cpu limit | `.HostConfig.NanoCpus` | 0.5 CPU | 500000000 | yes |
| workspace mount | `.Mounts` entry destination `/work` | per-attempt bind mount (only host path exposed) | one bind mount at `/work`, `RW=true`, source under store temp; no other mounts, no `/work` tmpfs | yes |
| privileged | `.HostConfig.Privileged` | false | false | yes |
| devices / ports | `.HostConfig.Devices`, `PortBindings` | none | empty | yes |
| host binds | `.Mounts` must contain only the per-attempt `/work` workspace bind | workspace only | exactly one bind mount (`/work`); no other host paths | yes |
| Docker socket exposure | `.Mounts` scan for `docker.sock` | never mounted | none | yes |
| labels | `.Config.Labels` | `run_id`, `attempt` | present and equal | yes |

The Docker socket boundary (ADR 003): the worker process is the only Docker daemon client; agent
containers never receive `/var/run/docker.sock`, other host binds, devices or published ports.
The single host path exposed is the per-attempt workspace directory (`STORE_DIR/tmp/ws-<run>-<attempt>-*`)
bind-mounted at `/work`; it is cleaned after the workspace snapshot. On Linux a trusted helper
container chowns `/work` to uid 10001 before the run and back to the worker uid/gid after it so
the snapshot can read/cleanup without losing isolation; on Windows Docker Desktop the bind mount
is already writable and no helper chown is needed.

### Behavioural checks (same run)

| Check | Test | Observed | Pass? |
|---|---|---|---|
| Agent runs as uid 10001 and can write `/work` | `test_agent_runs_as_uid_10001_and_writes_only_workspace` | `os.getuid() == 10001`; `/work/out.txt` written and read back; exit 0 | yes |
| Read-only rootfs rejects writes outside workspace | same test | writing `/etc/should_fail` exits nonzero (`EROFS`) | yes |
| Network `none` blocks outbound connection | `test_network_none_blocks_outbound_connection` | `socket.connect(('1.1.1.1', 80))` exits nonzero | yes |

### Bounded stdout/stderr capture (M2-T04)

`DockerSandboxRunner` streams both pipes through reader threads into an `OutputStore`
(`outputs/<run_id>/<attempt>/stdout.txt` and `stderr.txt`, temp file + `os.replace`). Every stream
is drained completely so a chatty container cannot block on a full pipe; only the first
`output_bytes` bytes are persisted and truncation is returned as a flag and surfaced in the
succeeded run output.

| Check | Test | Input → cap | Observed | Pass? |
|---|---|---|---|---|
| Truncation at cap | `test_output_capture_bounded_and_truncation_flag` | 5,000 B stdout / 3,000 B stderr, cap 100 B | stored 100 B `A…` / 100 B `B…`; `stdout_truncated=True`, `stderr_truncated=True`; refs `outputs/<run_id>/1/stdout.txt` / `stderr.txt` | yes |
| Under cap is exact | same test | `hi` / `oops`, cap 100 B | stored exactly `hi` / `oops`; both flags false | yes |
| Large output drained | `test_large_output_is_drained_when_capped` | 2,000,000 B stdout, cap 1,024 B | exit 0 without hanging; stored file exactly 1,024 B; truncated true | yes |
| Exact cap not truncated | `test_capture_exact_limit_is_not_truncated` (unit) | 10 B, cap 10 B | stored 10 B; `truncated=False` | yes |
| Zero cap | `test_capture_zero_bytes_is_truncated_when_input_exists` (unit) | 1 B, cap 0 B | stored 0 B; `truncated=True` | yes |

### Timeout termination: SIGTERM → grace → SIGKILL (M2-T05)

On wall-clock expiry the runner sends `SIGTERM` to the container, polls `docker inspect` every
50 ms up to `grace_seconds` (default 5.0 s, configurable on `DockerSandboxRunner`), and sends
`SIGKILL` only if the container is still running after the grace period.

| Behaviour | Test (`tests/integration/test_sandbox_signals.py`) | Setup | Observed | Pass? |
|---|---|---|---|---|
| Graceful agent exits on SIGTERM before grace expires | `test_timeout_sends_sigterm_and_graceful_agent_exits_before_grace` | agent installs SIGTERM handler, prints `ready`, sleeps 30; wall 1 s, grace 5 s | `timed_out=True`, exit code 143, elapsed < 4 s, stdout capture `ready\nsigterm\n` | yes |
| Trap-ignoring agent is SIGKILLed after grace | `test_timeout_kills_container_after_grace_when_sigterm_is_ignored` | agent sets `SIGTERM` to `SIG_IGN`, prints `ready`, sleeps 30; wall 1 s, grace 1 s | `timed_out=True`, exit code 137, elapsed ≥ 1.7 s and < 15 s, stdout capture `ready\n`, container removed | yes |

### Workspace manifest schema v1 (M2-T06)

Module: `src/agent_platform/workspace/manifest.py` (`Manifest`, `ManifestEntry`,
`ManifestStats`, `ManifestError`, `build_manifest`). Unit tests:
`tests/unit/test_workspace_manifest.py` — local run: **34 passed, 1 skipped** (real-symlink builder
test skipped on this Windows user because symlink creation is not permitted; CI Linux runs it).

| Property | Test | Observed | Pass? |
|---|---|---|---|
| Entries sorted in UTF-8 byte order; dirs and files both listed | `test_build_manifest_entries_sorted_and_stats` | `a.txt`, `emptydir`, `sub`, `sub/b.txt`, `sub/c.bin`, `z.txt`; `sub` is a `dir` entry | yes |
| Stats | same test | 4 files, 2 dirs, 0 symlinks, total 17 B, 3 unique blobs, unique 12 B, `dedup_ratio = 0.25` (`1 - 3/4`) | yes |
| Determinism (same tree → identical bytes) | `test_manifest_bytes_are_deterministic` | identical bytes across rebuild, mtime change, and different creation order; canonical JSON + trailing newline | yes |
| Roundtrip | `test_roundtrip_preserves_entry_fields`, `test_empty_tree_manifest` | `from_bytes(to_bytes())` identical; empty tree gives zero stats and `dedup_ratio=0.0` | yes |
| Schema version fail-closed | `test_unknown_schema_version_rejected` | `0`, `2`, `"1"`, `None` raise `ManifestError` | yes |
| Path safety (schema level) | `test_malicious_or_malformed_paths_rejected` | rejects `""`, `/abs`, `../up`, `a/../b`, `a//b`, `./a`, `a\b`, `C:/win`, `a/./b`, `trailing/` | yes |
| Symlink containment | `test_escaping_or_invalid_symlink_targets_rejected`, `test_symlink_target_inside_root_is_allowed` | rejects absolute, drive, backslash, empty, `..` to root, and escaping targets; allows `out/link -> ../data/a.csv` | yes |
| Ordering + uniqueness | `test_entries_must_be_sorted_and_unique` | unsorted or duplicate paths raise `ManifestError` | yes |
| File entry validation | `test_invalid_file_entries_rejected` | negative/non-int size, bad sha256, bad mode, unknown type rejected | yes |
| Builder symlink roundtrip + escape rejection | `test_symlink_entry_roundtrip_and_escape_rejected` | skipped locally (Windows symlink permission); expected to run in CI Linux | n/a locally |

### Content-addressed blob store + fail-closed restore (M2-T07)

Modules: `src/agent_platform/workspace/blobs.py` (`BlobStore`, `BlobStoreError`,
`BlobMissingError`, `BlobCorruptError`) and `workspace/snapshot.py` (`snapshot_workspace`,
`restore_workspace`). Unit tests: `tests/unit/test_blob_store.py` (13 cases) and
`tests/unit/test_workspace_snapshot.py` (8 cases) — local run: **21 passed, 1 skipped** in
snapshot file (symlink restore skipped on this Windows user; CI Linux runs it). Whole
non-integration suite after M2-T07: 169 collected, 167 passed, 2 skipped locally.

Layout: blobs at `blobs/sha256/<first2>/<full64>`; manifests at
`manifests/<run_id>/<attempt>.json`. Blob writes use a temp file in the same directory and
`os.replace`; in-process writes for the same digest are serialized and verify the winning blob
on an `os.replace` conflict.

| Property | Test | Observed | Pass? |
|---|---|---|---|
| Content addressing | `test_put_bytes_writes_content_addressed_blob`, `test_put_file_streams_from_source` | digest = SHA-256(content), blob at `blobs/sha256/<first2>/<full64>`, content roundtrips | yes |
| Idempotent / no temp residue | `test_put_bytes_same_content_is_idempotent_and_leaves_no_temp_files` | same digest, blob dir contains only the blob | yes |
| Missing blob fails closed | `test_missing_blob_fails_closed` | `BlobMissingError` includes the digest; `verify` fails too | yes |
| Corrupt blob fails closed | `test_corrupt_blob_fails_closed_and_names_the_blob` | tampered bytes raise `BlobCorruptError` naming the digest | yes |
| Size verification | `test_verify_checks_expected_size` | wrong expected size raises `BlobCorruptError` | yes |
| Invalid digest rejected | `test_invalid_digest_rejected` (5 cases) | empty/short/uppercase/non-hex/traversal digests raise `ValueError` | yes |
| Replace failure leaves no blob/temp | `test_atomic_write_cleans_temp_file_when_replace_fails` | simulated `os.replace` error leaves zero files | yes |
| Concurrent identical put is safe | `test_concurrent_put_same_blob_is_safe` | 8 concurrent puts yield one valid blob, no temp residue | yes |
| Snapshot stores unique blobs + manifest | `test_snapshot_stores_blobs_and_manifest_atomically` | duplicate content stored once (2 blob files for 4 files); manifest bytes equal `Manifest.to_bytes()` | yes |
| Restore is byte-equivalent | `test_restore_roundtrip_is_byte_equivalent` | full tree equality including empty dir | yes |
| Symlink restore | `test_restore_symlink_when_supported` | skipped locally (Windows symlink permission); CI Linux | n/a locally |
| Corrupt blob fails closed with no partial dest | `test_corrupt_blob_fails_closed_and_leaves_no_partial_destination` | preflight raises `BlobCorruptError` naming hash; destination absent; no staging leftovers | yes |
| Missing blob fails closed with no partial dest | `test_missing_blob_fails_closed_and_leaves_no_partial_destination` | `BlobMissingError`; destination absent | yes |
| Non-empty destination rejected | `test_restore_rejects_non_empty_destination` | `ManifestError`; existing file untouched | yes |
| Directly constructed unsafe manifest rejected | `test_restore_rejects_directly_constructed_unsafe_manifest` | `ManifestError` before any write; no file escaped | yes |
| Manifest overwrite guard | `test_snapshot_refuses_to_overwrite_manifest_with_different_bytes` | saving different bytes for same run/attempt raises `ManifestError`; same bytes idempotent | yes |

### Restore fixture/property suite (M2-T08)

Test file: `tests/unit/test_workspace_fixtures.py` — local run: **20 passed, 3 skipped** (3
Windows-only skips: POSIX permission-bit test and the two real-symlink snapshot tests; CI Linux
runs them). Whole non-integration suite after M2-T08: 192 collected, 187 passed, 5 skipped
locally; after M2-T09 optimisation tests it is **206 collected, 201 passed, 5 skipped locally**.

| Requirement | Test | Observed | Pass? |
|---|---|---|---|
| Duplicates restored to every path | `test_duplicate_content_restored_to_every_path` | 5 files / 3 unique blobs / 3 blob files; `dedup_ratio=0.4`; byte-equivalent tree | yes |
| Empty files + empty dirs | `test_empty_files_and_empty_dirs` | 0-byte files (sha256 of empty) and nested empty dirs preserved | yes |
| Unicode, spaces, dotfiles, long names | `test_unicode_spaces_dotfiles_and_long_names` | Vietnamese/Japanese/emoji names, `.hidden`, punctuation, nested path, long filename (portable length on Windows, longer on Linux) roundtrip identical; manifest entries sorted UTF-8 bytes | yes |
| Large file | `test_large_file_roundtrip` | 5 MiB file: size + bytes identical after restore | yes |
| Seeded random trees | `test_seeded_random_trees_restore_byte_equivalent` (seeds 1–5) | 100% tree equivalence (types, bytes, names, empty dirs); stats match files/total bytes | yes |
| POSIX modes (CI Linux) | `test_posix_file_mode_is_restored` | skipped on Windows; asserts 0750 restored on POSIX | n/a locally |
| Symlink escape rejected on snapshot | `test_symlink_escaping_workspace_rejected_on_snapshot`, `..._nested_...` | skipped locally (Windows symlink permission); no manifest written when rejected | n/a locally |
| Traversal / absolute / drive / symlink-escape on restore | `test_restore_rejects_malicious_entries_with_zero_writes_outside_dest` (6 cases) | all raise `ManifestError`; destination and outside paths absent | yes |
| Malformed manifest bytes fail closed | `test_malformed_manifest_bytes_fail_closed` (5 cases) | invalid JSON, non-UTF8, missing fields, wrong types, incomplete stats rejected | yes |
| Stale attempt cannot write or overwrite newer manifest | `test_stale_attempt_cannot_write_manifest_or_overwrite_newer_attempt` | attempt 1 after attempt 2 raises; `1.json` absent; `2.json` bytes unchanged; attempt 3 allowed | yes |
| Partial snapshot failure + retry | `test_partial_snapshot_failure_leaves_no_manifest_and_retry_succeeds` | simulated disk error leaves no manifest; retry succeeds and restores equivalent tree | yes |
| Concurrent snapshots/restores | `test_concurrent_snapshots_and_restores_of_identical_content_are_safe` | two concurrent snapshots + two concurrent restores: blobs verify, manifests match, both destinations equivalent | yes |
| Restore write failure cleanup | `test_restore_write_failure_cleans_staging_without_partial_dest` | simulated `os.replace` error leaves no destination and no staging dir | yes |

### Workspace restore / snapshot integration (M2-T13)

Tests: `tests/integration/test_sandbox_workspace.py` (3) and the `RUNNER=sandbox` worker test in
`test_sandbox_runner.py`; M1 lifecycle integration runs under `RUNNER=sandbox` in CI.

| Behaviour | Test | Observed | Pass? |
|---|---|---|---|
| Workspace manifest restored into container `/work` before start | `test_workspace_restored_before_and_snapshotted_after` | seeded `in.txt`, `sub/nested.txt` readable inside container; container writes `out.txt` (uppercased) and `new.txt` | yes |
| Workspace snapshotted to manifest after run, ref stored on run | same test + `test_runner_config_sandbox_uses_docker_and_stores_workspace_manifest` | `result.workspace_out == manifests/<run>/1.json`; `runs.output.workspace_out` equals that ref; restored tree has original + new files | yes |
| Host workspace cleaned after snapshot | same test | no `ws-*` host workspace dirs remain under store `tmp/` | yes |
| `workspace_in` path escape rejected | `test_workspace_in_outside_store_rejected` | `../outside.json` -> `error=sandbox_failed`, container not started, no leftovers | yes |
| Escaping symlink created by agent fails snapshot (fail closed) | `test_escaping_symlink_from_sandbox_fails_snapshot` | container creates `/work/escape -> ../../etc/passwd`; snapshot rejects (`ManifestError`) -> `error=sandbox_failed`, `workspace_out=None` | yes |
| Sandbox input accepted by API schema | `tests/api/test_api.py::test_sandbox_input_is_accepted_by_schema`, `..._invalid_sandbox_input_returns_422` | `image` + `command` + optional `workspace_in` accepted (201); empty command rejected (422) | yes |

The workspace is a per-attempt bind mount (tmpfs `/work` was replaced in M2-T13 so files survive
after container exit for the post-run snapshot; only this dedicated directory is exposed, cleaned
after snapshot, no Docker socket/other host paths). On Linux a trusted helper container chowns
`/work` before/after; on Windows no helper is needed.

### Runner facts → M1 lifecycle mapping (M2-T02, re-run with hardened flags + bounded output)

Test files: `tests/integration/test_sandbox_runner.py` (12 tests: 5 direct `DockerSandboxRunner`
facts + 2 bounded-output tests + 5 `Worker` mappings), `test_sandbox_isolation.py` (3),
`test_sandbox_signals.py` (2), all passed locally in 24.2 s: **17 passed, 0 failed, 0 skipped**.

| Case | Sandbox facts | Worker result | Error code | Terminal events | Pass? |
|---|---|---|---|---|---|
| success | `exit_code=0` | `succeeded` | none | 1× `run.succeeded` | yes |
| non-zero exit | `exit_code=7` / `3` | `failed` (permanent, no retry) | `sandbox_exit_nonzero` | 1× `run.failed` | yes |
| wall timeout | `timed_out=True` | `timed_out` (no retry) | `runner_timeout` | 1× `run.timed_out` | yes |
| OOM kill | `oom_killed=True`, `exit_code=137` | `failed` | `sandbox_oom` | 1× `run.failed`, 0× `run.timed_out` | yes |
| image missing | `error="image_missing"` | `failed` (permanent) | `sandbox_image_missing` | 1× `run.failed` | yes |
| daemon unavailable | `error="daemon_unavailable"` | retry scheduled (transient) | retry event code `sandbox_daemon_unavailable` | retry then success on attempt 2 | yes |

## 2. Worse than expected

- A tmpfs mount at `/work` defaults to root ownership; the uid 10001 agent got `PermissionError`
  writing `/work/out.txt` even though the rootfs was read-only-correct. Fixed by mounting
  `uid=10001,gid=10001,mode=1777` and asserting those tokens from `HostConfig.Tmpfs`.
- On this Docker Desktop WSL2 engine, tmpfs mounts are reported under `HostConfig.Tmpfs` and
  `.Mounts` is empty; the inspect assertion therefore reads `HostConfig.Tmpfs` (plus a scan of
  `.Mounts` to prove no `docker.sock` mount).
- Docker's `--security-opt no-new-privileges` is reported verbatim as `no-new-privileges` (not
  normalised to `no-new-privileges:true`), so the test accepts either prefix.
- Earlier, the OOM integration test failed until the runner applied `--memory`/`--memory-swap`
  (the first version of the runner only detected `OOMKilled` after the fact). Memory limits are now
  part of the run command, not just inspect metadata.
- On the GitHub Actions Linux runner a single 200 MiB `bytearray` allocation raised Python
  `MemoryError` (exit 1, `OOMKilled=false`), mapping to `sandbox_exit_nonzero` instead of
  `sandbox_oom`; the local Docker Desktop kernel OOM-killed it. A 1 MiB touched-chunk loop still
  failed intermittently in one CI run, so the OOM fixtures now write to the container's `/dev/shm`
  tmpfs (`dd`, default 64 MiB) under a 32 MiB cgroup limit, where the page charge cannot allocate
  gracefully and the kernel OOM-kills `dd` (exit 137, `OOMKilled=true`).
- The `docker inspect` isolation test first raced the container start (`State.Running` briefly
  false between create and start) when the runner moved from `subprocess.run` to `Popen`; the
  helper now waits for `State.Running is True` before asserting.
- Output refs are plain store paths under `STORE_DIR` (`outputs/<run>/<attempt>/…`); workspace
  files are content-addressed blobs under `STORE_DIR/blobs/sha256/…`. Unifying output refs into the
  CAS store is optional follow-up, not a correctness requirement.
- On Windows two threads can race `os.replace` on the same blob (sharing violation); the blob
  store serializes in-process writes per digest and verifies the winner's blob on conflict
  (`BUG-009`). Cross-process identical writes still rely on atomic replace + hash verification on
  read.
- Windows `MAX_PATH` limits filenames under long staging paths; the fixture suite uses a shorter
  long-name length on Windows and exercises the longer name in CI Linux. Cross-platform path
  length is a known Windows limitation, not a Linux/macOS issue.
- Stale-attempt protection in M2 is ordering-based (`attempt` number in the manifest namespace);
  M3 replaces this with attempt-token fencing on every worker write.
- The first version of the runner killed containers immediately with the default `docker kill`
  signal (SIGKILL); timeout tests now prove the two-stage SIGTERM → grace → SIGKILL sequence and
  that a well-behaved agent exits with code 143 before the grace deadline.
- For the trap-ignoring fixture the whole timeout path costs wall + grace (2 s in the test with
  grace 1 s); the default grace stays 5 s as the design open question suggested, exercised by the
  graceful-exit test (handler exit does not wait for it). A shorter grace can be configured per
  runner when workloads are known to be cooperative.

## 3. Decision

- ADR 003 (per-run Docker container as the boundary) is implemented for the runner command with
  the controls in the table above; the Docker socket remains a privileged boundary held only by the
  worker.
- Hardcoded uid/gid `10001:10001`, `/work` tmpfs size = `memory_mb` MiB, and env values
  `HOME=/work`, `TMPDIR=/work`, `PYTHONDONTWRITEBYTECODE=1`; no secrets are passed in M2 yet
  (`secret_refs` is empty; injection arrives with the policy/gateway work in M4).
- Runner facts map onto distinct M1 terminal states/codes: timeout is `timed_out`, OOM is failed
  `sandbox_oom`, non-zero exit is failed `sandbox_exit_nonzero`, missing image is failed
  `sandbox_image_missing`, daemon outage is transient.

## 4. Next

1. M2-T10..T11 — run the full 20k–50k × dupes 0/30/70% matrix and profile the selected path
   with cProfile/py-spy; decide packing from profile evidence.
2. M2-T12 — complete `reports/snapshot_benchmark.md` with baselines, p50/p95 and workloads where
   the chosen method loses.
3. M2-T13 — wire `RUNNER=sandbox` into the M1 worker/API lifecycle with workspace restore/snapshot.

## 5. Limitations

- This report is **in progress**: full snapshot/restore 20k–50k benchmark and profiling, and M1
  integration under `RUNNER=sandbox` are not measured yet. Manifest v1, blob store, fail-closed
  restore, fixture/property suite, T09 optimisation candidates and bounded output are measured above.
- Isolation is Docker container isolation on a single host; the Docker daemon is trusted. No
  container-escape audit, no gVisor/microVM, no seccomp profile tuning beyond Docker default.
- CPU/pids exhaustion behaviour is asserted from inspect limits, not measured under stress.
- `python:3.12-slim` was used for tests; other images (with different users/tools) must keep the
  numeric `10001:10001` user and a writable `/work` workspace. The workspace bind mount path is
  passed to the Docker daemon by the worker; on Linux ownership is handed to 10001 by a trusted
  helper container before/after the run.
- No secrets or egress allowlists exist yet (egress is `none` only).

## 6. Gate checklist (from milestone doc)

- [x] chosen isolation mechanism documented with privileged-boundary trade-offs — ADR 003 proposed (acceptance at M2-T14); controls + evidence above
- [x] real runner outputs map correctly to run status and logs — exit/timeout/OOM/image-missing/daemon-down mapping + bounded output refs/truncation flags measured
- [ ] security and integrity tests pass — isolation + fact mapping pass; path/integrity pending T06-T08
- [ ] M1 integration still passes with the real runner — pending M2-T13 (`RUNNER=sandbox` wiring)
