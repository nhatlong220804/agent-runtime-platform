# sandbox_security

| Field | Value |
|---|---|
| Report | `sandbox_security` |
| Milestone | M2 — Sandbox isolation + integrity |
| Status | in progress (isolation controls + runner fact mapping measured; workspace path/integrity tests pending T06-T08) |
| Date | 2026-12-17 |
| Commit | M2-T03 commit on `main` (see `git log`) |
| Environment | Windows 11 Pro host, Docker Desktop 4.103.0 / Engine 29.10.2, WSL2, cgroup v2, overlayfs — full details in `reports/m2-environment.md`; image `python:3.12-slim`; `python:3.12.10` venv for pytest |
| Reproduce | `pytest -m integration tests/integration/test_sandbox_isolation.py tests/integration/test_sandbox_runner.py` (requires Docker daemon + image) |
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
| tmpfs workspace | `.HostConfig.Tmpfs["/work"]` | `rw,noexec,nosuid,nodev,size=64m,uid=10001,gid=10001,mode=1777` | same token set | yes |
| privileged | `.HostConfig.Privileged` | false | false | yes |
| host binds / devices / ports | `.HostConfig.Binds`, `Devices`, `PortBindings` | none | empty | yes |
| Docker socket exposure | `.Mounts` scan for `docker.sock` | never mounted | none | yes |
| labels | `.Config.Labels` | `run_id`, `attempt` | present and equal | yes |

The Docker socket boundary (ADR 003): the worker process is the only Docker daemon client; agent
containers never receive `/var/run/docker.sock`, host binds, devices or published ports.

### Behavioural checks (same run)

| Check | Test | Observed | Pass? |
|---|---|---|---|
| Agent runs as uid 10001 and can write `/work` | `test_agent_runs_as_uid_10001_and_writes_only_workspace` | `os.getuid() == 10001`; `/work/out.txt` written and read back; exit 0 | yes |
| Read-only rootfs rejects writes outside workspace | same test | writing `/etc/should_fail` exits nonzero (`EROFS`) | yes |
| Network `none` blocks outbound connection | `test_network_none_blocks_outbound_connection` | `socket.connect(('1.1.1.1', 80))` exits nonzero | yes |

### Runner facts → M1 lifecycle mapping (M2-T02, re-run with hardened flags)

Test files: `tests/integration/test_sandbox_runner.py` (10 tests: 5 direct `DockerSandboxRunner`
facts + 5 `Worker` mappings), all passed locally in 7.9 s with the 3 isolation tests: **13 passed,
0 failed, 0 skipped**.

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

1. M2-T04 — bounded stdout/stderr capture to store refs with truncation flag (cap test).
2. M2-T05 — SIGTERM → grace → SIGKILL path with a trap-ignoring fixture.
3. M2-T06..T08 — manifest v1, content-addressed blob store, path/symlink/corrupt-blob tests;
   then complete this report (workspace path/integrity section and remaining gate checkboxes).

## 5. Limitations

- This report is **in progress**: workspace manifest/path-safety, corrupt/missing blob, output cap,
  concurrent snapshot/restore and M1 integration under `RUNNER=sandbox` are not measured yet.
- Isolation is Docker container isolation on a single host; the Docker daemon is trusted. No
  container-escape audit, no gVisor/microVM, no seccomp profile tuning beyond Docker default.
- CPU/pids exhaustion behaviour is asserted from inspect limits, not measured under stress.
- `python:3.12-slim` was used for tests; other images (with different users/tools) must keep the
  numeric `10001:10001` user and writable tmpfs assumptions.
- No secrets or egress allowlists exist yet (egress is `none` only).

## 6. Gate checklist (from milestone doc)

- [ ] chosen isolation mechanism documented with privileged-boundary trade-offs — ADR 003 proposed; evidence above; acceptance at M2-T14
- [ ] real runner outputs map correctly to run status and logs — measured for exit/timeout/OOM/image-missing/daemon-down; output logs refs arrive with T04/T07
- [ ] security and integrity tests pass — isolation + fact mapping pass; path/integrity pending T06-T08
- [ ] M1 integration still passes with the real runner — pending M2-T13 (`RUNNER=sandbox` wiring)
