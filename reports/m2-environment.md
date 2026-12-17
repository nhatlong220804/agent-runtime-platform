# m2-environment

| Field | Value |
|---|---|
| Report | `m2-environment` |
| Milestone | M2 — S0 Environment (M2-T01) |
| Status | complete |
| Date | 2026-12-17 |
| Recorded by | Nguyen Hong Nhat Long (repo owner) on the benchmark host; re-check before every benchmark row |
| Commit | `dae32da` (M1 close) — environment record added on top |
| Host | Windows 11 Pro 10.0.26300 (build 26300), x86_64, hostname `SUBIN` |
| CPU | 13th Gen Intel Core i5-13400F — 10 physical cores / 16 logical processors, 2.5 GHz base |
| RAM (host) | 34,180,792,320 bytes = 31.8 GiB |
| Disk | `C:` NTFS on NVMe SSD (CT1000P3SSD8, 1 TB class; 325.3 GB free at record time) |
| Docker Desktop | 4.103.0 (249122), WSL2 engine (`docker-desktop` distro, WSL 3.0.5.0, kernel 6.18.58.1-1 / `6.18.58.1-microsoft-standard-WSL2`, WSLg 1.0.79) |
| Docker Engine | client 29.10.2, server 29.10.2 (linux/amd64), containerd 2.4.2 / snapshotter `io.containerd.snapshotter.v1` |
| Docker Compose | v5.8.1 |
| Docker VM resources | 16 CPUs, 15.54 GiB RAM visible to the Linux engine (Docker Desktop default allocation from 31.8 GiB host) |
| Storage driver | `overlayfs` (containerd snapshotter), cgroup v2 (`cgroupfs`), seccomp + cgroupns enabled |
| Docker root dir | `/var/lib/docker` (inside the WSL2 VM) |
| Docker available locally? | **Yes** — installed and verified 2026-12-17 after a Windows reboot (WSL + VirtualMachinePlatform enabled) |
| Reproduce | `docker version` ; `docker compose version` ; `docker info` ; `wsl --version` ; `Get-CimInstance Win32_Processor` |

## 1. Measured

| Metric | Value | Unit | Method / definition | Target | Pass? | Notes |
|---|---|---|---|---|---|---|
| Docker daemon reachable from local shell | yes | check | `docker version` → client 29.10.2 / server 29.10.2 (`desktop-linux` context) | available | yes | `docker` is on the machine PATH (`C:\Program Files\Docker\Docker\resources\bin`) |
| Docker Compose version | 5.8.1 | version | `docker compose version` | v2+ | yes | |
| Compose stack builds and starts locally | 5 services Up/healthy; migrate exits 0 | check | `docker compose up -d --build` | clean start | yes | api healthy, postgres healthy, redis healthy, worker up, migrate exited |
| Compose smoke locally | passed | check | `python scripts/smoke.py` against `http://localhost:8000` | pass | yes | 201 create → 200 replay → worker `succeeded` → ordered events; see `reports/m1-verification.md` local follow-up |
| API idempotency transcript locally | 201 / 200 (same id) / 409 `idempotency_conflict` | status codes | `POST /runs` with same/different body, same `Idempotency-Key` | 201/200/409 | yes | run id `8542a29a-…` from smoke; conflict body `{"error":{"code":"idempotency_conflict",…}}` |
| Engine storage driver | overlayfs | driver | `docker info` | recorded | yes | containerd snapshotter; not the legacy `overlay2` |
| cgroup version | 2 | cgroup | `docker info` | v2 | yes | |
| Engine CPUs / RAM | 16 / 15.54 GiB | count / GiB | `docker info --format` | recorded | yes | host 10 cores / 16 logical, 31.8 GiB; Docker Desktop WSL2 default split |
| Host disk free | 325.3 | GB | `Get-PSDrive C` | enough for 20k-50k file datasets | yes | NTFS on NVMe SSD |
| Images built | api / worker / migrate 275 MB each; postgres:16-alpine 435 MB; redis:7-alpine 58.5 MB | MB | `docker images` | recorded | yes | |

## 2. Worse than expected

- At M1 verification time (same day, earlier) Docker was **not installed** on this host; the M1
  compose smoke therefore ran on GitHub Actions first. Installing Docker required elevation (UAC),
  enabling `Microsoft-Windows-Subsystem-Linux` + `VirtualMachinePlatform` (DISM exit 3010) and a
  Windows reboot; `wsl --install --no-distribution` installed WSL 3.0.5. After reboot Docker
  Desktop started on its own with license version 2 already recorded and the engine healthy.
- Docker Desktop reports `CPUs: 16` while `Win32_Processor` reports 10 physical / 16 logical cores,
  and gives the Linux VM 15.54 GiB of the 31.8 GiB host RAM. Benchmark reports must name the VM
  limits, not assume bare-metal resources.
- The storage driver is `overlayfs` (containerd snapshotter), not the legacy `overlay2`; any
  file-system discussion in the snapshot benchmark must use the observed driver.
- Compose publishes no host ports for PostgreSQL/Redis (`postgres` and `redis` are internal to the
  compose network); host-side `pytest -m integration` therefore still needs service containers in
  CI or a temporary port override, while compose smoke runs through the API on port 8000.

## 3. Decision

- **M2 proceeds on this host** with Docker Desktop 4.103.0 / Engine 29.10.2 (WSL2 backend,
  cgroup v2, overlayfs). The M2-T01 gate condition is met: the environment is recorded before any
  sandbox or benchmark code.
- Keep benchmark protocol controls (from M2 milestone §7): run all methods on the same dataset
  copies, randomised order, same cache state labels, ≥5 repetitions after 1 warm-up, and record
  host + Docker VM limits in every benchmark report header. CI runners are never used for
  performance numbers.
- Re-run `docker info` and the host commands above at the start of every benchmark session; if the
  Docker Desktop allocation, storage driver or disk changes, update this report before timing.

## 4. Next

1. M2-T02 — `SandboxRunner` protocol + `SandboxResult`; worker maps success / exit 1 / timeout /
   OOM / image-missing to M1 statuses with one terminal each.
2. M2-T03 — container isolation controls asserted via `docker inspect` (uid 10001, cap-drop ALL,
   no-new-privileges, read-only rootfs, tmpfs workspace, pids/mem/cpu/wall limits, network none).
3. M2-T06 — manifest schema v1 + determinism tests (needed before snapshot/restore benchmarks).

## 5. Limitations

- This is a single-host, WSL2-backed Docker Desktop environment; numbers are not comparable to a
  native Linux host or to CI runners.
- No GPU passthrough was tested (`nvidia` runtime is listed by `docker info` but unused).
- No Kubernetes/kind cluster is installed yet (M6-T04).
- Docker Desktop licensing/sign-in state is out of scope for this report.

## 6. Gate checklist (from milestone doc)

- [x] Docker environment record exists before M2 benchmark work — this report (Docker Desktop 4.103.0, Engine 29.10.2, WSL2, cgroup v2, overlayfs, host specs, local smoke green)
