# ADR 003 — Per-Run Docker Container as the Sandbox Boundary

| Field | Value |
|---|---|
| Status | accepted (M2-T14) — isolation controls + per-attempt workspace bind mount implemented and tested |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/002-sandbox-workspace.md |

## Context

The platform executes packaged agents supplied by teams. Agent code is untrusted from the
control plane's point of view. It must not read host secrets, escape its workspace, exhaust the
host, or reach the network beyond policy. The sandbox is also the milestone where
timeout/OOM/signal outcomes must map cleanly onto the M1 run lifecycle.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Subprocess with rlimits | no daemon, fast startup | weaker isolation: shared filesystem view, same namespaces unless manually built, harder to bound everything | rejected |
| Docker container per run (chosen) | real boundary (namespaces, cgroups), standard tooling, inspectable with `docker inspect` | daemon availability on dev machine; startup latency; daemon is a privileged dependency | chosen |
| Docker socket mounted into worker container | lets a container start siblings | the socket is equivalent to host root; mounting it into an agent-facing context is a known escape | rejected; the worker holds the socket only, the agent never does |
| gVisor / Firecracker / microVM | stronger kernel boundary, lower attack surface | extra runtime, slower start, more moving parts than M2 needs | out of scope; revisit if untrusted multi-tenant agents become a requirement |
| Kubernetes pod per run | isolation via cluster | heavier than a compose deployment; k8s only arrives in M6 | later if needed |

## Decision

Run each agent attempt in a Docker container started by the worker:

- worker process is the only client of the daemon; no container ever sees `/var/run/docker.sock`;
- container runs as non-root (uid 10001), with `--cap-drop ALL`, `no-new-privileges`, read-only
  root filesystem where supported, writable workspace on a tmpfs/bind mount, `pids`, memory and
  CPU limits, wall-clock kill (SIGTERM, grace, SIGKILL), network `none` in M2;
- secrets are injected as read-only files whose names come from a secret reference, never as
  image layers or audit-visible env values;
- stdout/stderr are captured with a byte cap and referenced by store key, not copied into the
  database in full;
- the sandbox returns facts (`exit_code`, `timed_out`, `oom_killed`, `duration_ms`, output refs,
  output manifest); only the worker writes the run's terminal state.

## Consequences

- Positive: the boundary is real and testable with `docker inspect`; the design is easy to explain
  in a review; timeout and OOM are distinguishable outcomes.
- Negative (accepted trade-off): Docker must exist on the worker host; container startup adds
  tens to hundreds of milliseconds per run; the daemon is a privileged component that must not
  be reachable from untrusted code.
- Negative: on the dev machine Docker may be absent at M1 time (CONSTRAINTS.md); M2 starts with an
  explicit environment check and records what was verified where.
- Harder later: per-run networking for M4 egress allowlists; consider a proxy instead of opening
  container networks broadly.

## Revisit trigger

Reopen if multi-tenant untrusted agents become a requirement, if measured container startup
dominates run latency on short runs, or if the dev/CI environment cannot provide a daemon. Then
evaluate gVisor/microVM or a worker-per-node isolation model.

## Spec vs reality

Implemented and verified in M2 (gate passed 2026-12-20; see `reports/sandbox_security.md`).

| Spec said | Reality was |
|---|---|
| Non-root uid 10001, cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs or bind workspace, pids/mem/cpu/wall limits, network none, no socket | All controls implemented and asserted from `docker inspect`; workspace is a per-attempt bind mount of a dedicated host directory (`/work`) so workspace files survive for post-run snapshot (tmpfs would disappear on exit). Only that directory is exposed; helper chown before/after on Linux; no Docker socket/other binds/devices/ports |
| Sandbox returns facts; worker writes terminal state | Implemented; `SandboxResult` includes workspace_out manifest ref; worker maps exit/timeout/OOM/image-missing/daemon-down to distinct lifecycle outcomes; no duplicate terminal event |
| Signals: SIGTERM -> grace -> SIGKILL | Implemented (`grace_seconds` default 5 s); cooperative handler exits 143 before grace, trap-ignoring fixture SIGKILLed after grace (137) |
