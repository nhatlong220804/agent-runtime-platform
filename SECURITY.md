# Security Policy

## Reporting a vulnerability

Please report security issues privately using GitHub's **Report a vulnerability** (Security
advisories) on this repository. Do not open a public issue for an exploitable problem. Include
the affected commit, reproduction steps and the impact you expect.

This is an early-stage project (`main`, pre-`v0.1.0`); there are no maintained release branches
yet. Reports are handled on a best-effort basis.

## Security model (current)

The platform is built in milestones; this section describes what is true today and what is not
yet implemented. Full details: [`docs/SECURITY_BASELINE.md`](docs/SECURITY_BASELINE.md),
[`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md), [`docs/adr/003-sandbox-isolation.md`](docs/adr/003-sandbox-isolation.md)
and [`reports/sandbox_security.md`](reports/sandbox_security.md).

### Implemented (M1–M2)

- **Isolated workload containers**: one Docker container per attempt, run as uid/gid
  `10001:10001` with `--cap-drop ALL`, `no-new-privileges`, read-only root filesystem, tmpfs
  `/work` (`rw,noexec,nosuid,nodev`, owned by `10001:10001`, mode `1777`), `network none`,
  pids/memory/memory-swap/CPU/wall-clock limits, no bind mounts, no devices, no published ports.
- **Docker socket boundary**: the worker process is the only Docker daemon client; agent
  containers never mount `/var/run/docker.sock`. Docker daemon access is a privileged boundary.
- **Bounded output**: container stdout/stderr are drained and capped at `output_bytes`; overflow
  is truncated and flagged rather than buffered without bound.
- **Timeout handling**: SIGTERM, then SIGKILL after a configurable grace period (default 5 s).
- **Workspace manifest v1**: canonical JSON; rejects unknown schema versions, absolute paths,
  `..`/`.`/empty segments, backslashes, drive prefixes and symlink targets that escape the
  workspace root.
- **Input validation**: bounded typed API requests, canonical request fingerprints, bounded
  error messages.

### Not yet implemented — do not assume these exist

- **No API authentication or authorization.** The control plane assumes a single trusted caller
  on a trusted network; do not expose it to the public internet.
- **No secrets injection or egress policy.** `secret_refs` is empty and egress is `none` only;
  secret injection and egress controls belong to later policy/gateway work.
- **No workspace blob store / restore yet.** The content-addressed blob store and restore path
  are being built in M2; until then no restore-path claims are made.
- **No attempt-token fencing or reaper yet.** Completion guards `status`, `row_version` and
  `attempt`; recovery fencing and chaos testing are M3.
- **No MCP gateway, tool policy, budgets, audit, observability or console yet.** These are
  designed for M3–M5.
- **Not production-ready.** No high-availability, exactly-once or multi-tenant isolation claims.

## Safe defaults for local use

- `.env` is git-ignored; never commit real credentials. `.env.example` lists names only.
- Compose publishes only the API on port 8000; PostgreSQL and Redis stay on the internal
  compose network. Change the default development credentials before any shared deployment.
- Run the stack locally or in an isolated environment; treat the compose file as a development
  and verification setup, not a hardened deployment.
