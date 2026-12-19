# Project Status

> Single source of truth for progress. Updated at the end of every session. Status changes only
> with evidence. Last updated: **2026-12-19** (M2-T01..T10 complete: optimisation pilot + generator/harness full-matrix commands ready).

## Snapshot

| Item | Value |
|---|---|
| Phase | M1 **complete** (gate passed); M2 **in progress** - M2-T01..T10 done (10/14 tasks; S3 optimisation + S4 harness/matrix commands) |
| Repository | Public GitHub repo `nhatlong220804/agent-runtime-platform`, branch `main`, CI green |
| Code written | M1 run foundation + M2 `sandbox/` contract, `DockerSandboxRunner` (isolation controls, bounded stdout/stderr capture to `STORE_DIR`, SIGTERM→grace→SIGKILL timeout, OOM/image facts), `SandboxTaskRunner` worker adapter, `workspace/manifest.py` (schema v1), `workspace/blobs.py` (content-addressed blob store + stale-attempt guard) and `workspace/snapshot.py` (snapshot + fail-closed restore with single-pass ingest, parallel jobs, incremental/warm snapshot, direct staging restore writes + final-swap retry), plus `scripts/gen_workspace.py`, `scripts/bench_workspace.py` (warm-up/verify cadence options), `scripts/run_bench_matrix.py` |
| Tests | 206 non-integration tests (201 passed, 5 skipped locally - Windows symlink/POSIX-mode skips; CI Linux runs them), 17 Docker sandbox integration tests (local; CI), 12 PostgreSQL/Redis integration tests (CI), compose smoke (CI + local) |
| Reports complete | 2 of 15 planned (`reports/m1-verification.md`, `reports/m2-environment.md`); `reports/sandbox_security.md` in progress; `reports/snapshot_benchmark.md` in progress (T09 pilot) |
| Milestone gates passed | 1 of 6 (M1) |
| Next action | M2-T11: profile selected snapshot/restore path with cProfile + py-spy (record top functions and share; decide packing from evidence), then M2-T12 full 20k/50k × dupes 0/30/70% matrix + final report |

## Milestones

| Milestone | Design | Tasks done | Gate | Report | Notes |
|---|---|---|---|---|---|
| M1 Foundation | implemented and verified | 21 / 21 | 8 / 8 passed | complete — `reports/m1-verification.md` | CI run 50032044745: `lint-test`, `integration`, `compose-smoke` all green |
| M2 Sandbox + workspace | draft (design complete) | 10 / 14 | 0 / 9 | in progress — S3 optimisation pilot + S4 generator/harness/full-matrix commands done; `sandbox_security.md` in progress; `snapshot_benchmark.md` pilot in progress | Windows host pilot (1,500 files, 30% dupes, 3 reps): cold dedup/restore slower than copy/tar; incremental warm snapshot faster than copy but slower than tar; full 20k–50k matrix run pending T12; 17 Docker integration + 206 non-integration tests |
| M3 Triggers + observability + recovery | draft (design complete) | 0 / 17 | 0 / 8 | not started | blocked by M2 |
| M4 MCP gateway + policy + budgets | draft (design complete) | 0 / 17 | 0 / 7 | not started | blocked by M3 |
| M5 Version diff + console | draft (design complete) | 0 / 13 | 0 / 8 | not started | blocked by M4 |
| M6 Delivery + operations | draft (design complete) | 0 / 13 | 0 / 10 | not started | blocked by M5 |

## Current focus

| Field | Value |
|---|---|
| Task | M2-T10 complete; next is M2-T11 |
| Blocked by | none for M2 on this host (Docker Desktop WSL2 verified; see `reports/m2-environment.md`) |
| Decisions open | none blocking M2 design; ADRs 002–010 remain proposed |
| Environment | Windows 11 Pro, Python 3.12.10, Docker Desktop 4.103.0 / Engine 29.10.2 / Compose v5.8.1 (WSL2, cgroup v2, overlayfs), 16 vCPU / 15.54 GiB Docker VM on i5-13400F / 31.8 GiB host, NTFS NVMe; GitHub Actions `ubuntu-latest` for CI |

## Next three actions

1. M2-T11 — profile the selected snapshot/restore path with cProfile + py-spy on the selected
   dataset; record top functions and share; decide packing from profile evidence.
2. M2-T12 — run the full 20k/50k × dupes 0/30/70% matrix using `scripts/run_bench_matrix.py`
   (container-side to avoid host NTFS overhead, or host-side with recorded env; >=5 reps,
   warm-up, cache labels, raw JSON kept) and complete `reports/snapshot_benchmark.md`.
3. M2-T13..T14 — wire `RUNNER=sandbox` into the worker/API lifecycle, accept ADR 002/003 and
   close the M2 gate.

## Evidence counters (proof inventory)

| Proof | Artifact | Status |
|---|---|---|
| API + state transitions | `reports/m1-verification.md` | complete |
| Real PostgreSQL/Redis integration | CI `integration` job (run 50032044745) | complete |
| Compose clean start + smoke | CI `compose-smoke` job (run 50032044745) + local Docker Desktop smoke (§1a) | complete (CI and local) |
| M2 environment record | `reports/m2-environment.md` | complete |
| Snapshot speedup + profile | `reports/snapshot_benchmark.md` | in progress (T09 pilot; full 20k–50k matrix + profile pending) |
| Sandbox security | `reports/sandbox_security.md` | in progress |
| Load + recovery | `reports/load_test.md`, `reports/chaos.md` | not started |
| Event query | `reports/event_query.md` | not started |
| Policy + approval safety | `reports/policy_adversarial.md` | not started |
| Cost accounting | `reports/model_cost.md` | not started |
| Version comparison | `reports/version_diff.md` | not started |
| Console e2e | `reports/console_e2e.md` | not started |
| Clean start + verification + release review | `reports/clean_start.md`, `reports/final_verification.md`, `reports/release_review.md` | not started |

## Session log (append-only)

| Date | What happened | Evidence | Next |
|---|---|---|---|
| 2026-12-17 | ROADMAP + charter + constraints + milestones M1-M6 written | docs/ROADMAP.md, docs/… | M1 design |
| 2026-12-17 | Full design docs 001-006, ADRs 001-010 (001 accepted, 002-010 proposed), working docs (status, task board, risks, claims, environment matrix, review rubric, templates) written; no code | `git log` | M1-T01 |
| 2026-12-17 | M1-T01..T21 implemented: domain, persistence, service, API, RQ worker, Dockerfile, compose, CI, smoke; 80 unit/API + 12 integration tests; CI fix for `run_events` FK flush (`e0747e3`); compose-smoke job added (`cd6b4bc`); smoke asserts ordered events (`c2005e9`). CI run 50032044745 green on all 3 jobs. Report + status docs updated. | `reports/m1-verification.md`, `git log c2005e9` | M2-T01 |
| 2026-12-17 | Installed WSL 3.0.5 + VirtualMachinePlatform + Docker Desktop 4.103.0 (Engine 29.10.2, Compose v5.8.1, WSL2) and rebooted; local `docker compose up -d --build` + `scripts/smoke.py` green; local 201/200/409 transcript verified; M2-T01 environment recorded. | `reports/m2-environment.md`, `reports/m1-verification.md` §1a | M2-T02 |
| 2026-12-17 | M2-T02 implemented: `sandbox/` contract + `DockerSandboxRunner` + `SandboxTaskRunner` worker adapter; worker maps exit 0 / exit nonzero / timeout / OOM / image-missing / daemon-unavailable with one terminal event. 108 unit/API tests + 10 Docker integration tests (local) green; CI green (`1bb5b8e`). | `tests/unit/test_sandbox_contract.py`, `tests/unit/test_sandbox_mapping.py`, `tests/integration/test_sandbox_runner.py` | M2-T03 |
| 2026-12-17 | M2-T03 implemented: container isolation controls (uid 10001, cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs `/work` with uid/gid/mode, network none, pids/mem/cpu limits) asserted via `docker inspect`; agent can write only `/work`; outbound network blocked. 13 Docker integration tests green locally. | `tests/integration/test_sandbox_isolation.py`, `reports/sandbox_security.md` | M2-T04 |
| 2026-12-17 | M2-T04 implemented: `OutputStore` + `capture_stream` bounded stdout/stderr to `STORE_DIR/outputs/<run>/<attempt>/{stdout,stderr}.txt` (temp + replace), drains full stream, truncation flags in `SandboxResult` and succeeded output; runner streams via `Popen` reader threads. 4 new unit tests + 2 new Docker integration tests (15 Docker integration total, 113 non-integration). | `src/agent_platform/sandbox/outputs.py`, `tests/unit/test_output_capture.py`, `reports/sandbox_security.md` | M2-T05 |
| 2026-12-17 | M2-T05 implemented: timeout path sends SIGTERM, polls `docker inspect` up to `grace_seconds` (default 5.0 s), then SIGKILL if still running; graceful handler exits code 143 before grace, trap-ignoring fixture killed with 137 after grace and container removed. 17 Docker integration tests green locally; CI OOM fixture fixed to allocate 1 MiB chunks (`d91cdfa`). | `tests/integration/test_sandbox_signals.py`, `reports/sandbox_security.md` | M2-T06 |
| 2026-12-17 | M2-T06 implemented: `workspace/manifest.py` schema v1 — canonical deterministic JSON, sorted/unique entries, dirs/files/symlinks, stats + dedup ratio, schema version rejection, path normalisation and symlink containment validation. 34 passed + 1 symlink skip locally (CI Linux runs it). CI green (`998bbb9`). | `src/agent_platform/workspace/manifest.py`, `tests/unit/test_workspace_manifest.py`, `reports/sandbox_security.md` | M2-T07 |
| 2026-12-17 | Repository presentation cleanup: rewrote README + ROADMAP in public-project style; added docs/architecture, case_study, bug_log, ENGINEERING_BAR, SECURITY.md, CONTRIBUTING.md; removed personal/meta docs and scrubbed job-search wording from all docs; links updated. | `README.md`, `docs/README.md`, `docs/case_study.md`, `docs/bug_log.md` | M2-T07 |
| 2026-12-17 | M2-T07 implemented: `workspace/blobs.py` content-addressed blob store (temp + `os.replace`, per-digest lock, verify on read, size/hash errors naming the blob) and `workspace/snapshot.py` snapshot + fail-closed restore (preflight blob verification, staging dir + atomic swap, post-write hash verify, no partial destination); 13 blob store + 8 snapshot/restore test cases (21 total; 1 symlink skip locally). 169 non-integration tests collected (167 passed, 2 skipped Windows symlink). | `src/agent_platform/workspace/blobs.py`, `snapshot.py`, `tests/unit/test_blob_store.py`, `tests/unit/test_workspace_snapshot.py`, `reports/sandbox_security.md` | M2-T08 |
| 2026-12-17 | M2-T08 implemented: 23 fixture/property tests (duplicates, empty files/dirs, Unicode/spaces/long names, 5 MiB file, 5 seeded random trees, symlink escape on snapshot, traversal/absolute/drive/symlink-escape entries on restore, malformed manifest bytes, stale attempt guard, partial snapshot failure + retry, concurrent snapshots/restores, write-failure staging cleanup, POSIX mode). `BlobStore.save_manifest` now rejects stale attempts when a newer manifest exists. 192 non-integration tests collected (187 passed, 5 skipped Windows skips). CI green `e938517` before this task. | `tests/unit/test_workspace_fixtures.py`, `src/agent_platform/workspace/blobs.py`, `reports/sandbox_security.md` | M2-T09 |
| 2026-12-17 | Onboarding/repo completeness audit: added `Makefile` + `.dockerignore`, clarified README quickstart and `pyproject.toml` metadata; verified `.\task.ps1 lint` (ruff clean), `.\task.ps1 test` (187 passed, 5 skipped, 29 deselected), `docker compose up -d --build` + `scripts/smoke.py` (smoke ok: created, replay, worker succeeded, event order), repo link check 0 missing, forbidden-wording grep clean. | `Makefile`, `.dockerignore`, `README.md`, `.github/pull_request_template.md` | M2-T09 |
| 2026-12-17 | Added living `docs/design_notes.md`: architectural patterns with evidence/status, production considerations (cold start latency not yet measured, Docker isolation depth + gVisor/Kata/Firecracker, cross-tier observability for end-to-end run tracing, other production concerns), update log; linked from README, docs map and CONTRIBUTING. | `docs/design_notes.md` | M2-T09 |
| 2026-12-17 | Added per-milestone work logs `docs/sessions/M1.md` … `M6.md` (entries separated by `---`, no session numbers), reconstructed M1 (3 entries) and M2 (7 entries) from git log/reports/status, M3–M6 stubs; linked docs map, CONTRIBUTING and README. | `docs/sessions/` | M2-T09 |
| 2026-12-17 | M2-T09 implemented: single-pass `BlobStore.ingest_file`, `has_blob`, `scan_tree`/`assemble_manifest` refactor, `snapshot_workspace(jobs, incremental)`, parallel restore + direct staging writes + final-swap retry (BUG-011); dataset generator + benchmark harness; pilot 1,500 files / 30% dupes / 3 reps raw JSON `reports/local/t09-candidates-1500-30.json`. 206 non-integration tests (201 passed, 5 skipped local). | `src/agent_platform/workspace/`, `scripts/gen_workspace.py`, `scripts/bench_workspace.py`, `reports/snapshot_benchmark.md` | M2-T10 |
| 2026-12-19 | M2-T10 implemented: `--warmup`, `--verify {every,first}` + protocol warning/verification metadata in `scripts/bench_workspace.py`; `scripts/run_bench_matrix.py` drives 20k/50k × dupes 0/0.3/0.7 matrix with raw JSON per combo; commands documented in `reports/snapshot_benchmark.md` (host + container-side); smoke-tested matrix driver (60 files × dupes 0/30%, copy/tar, verified) and container smoke (300/1,500 files 1 rep). Full matrix still pending T12; no speedup claim. Tests 206 (201 passed, 5 skipped local) unchanged. | `scripts/bench_workspace.py`, `scripts/run_bench_matrix.py`, `reports/snapshot_benchmark.md` | M2-T11 |
