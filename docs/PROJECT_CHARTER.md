# Project Charter

| Field | Value |
|---|---|
| Owner | Nguyen Hong Nhat Long |
| Repository status | M1-M6 complete (95/95 tasks, 6/6 milestone gates); `v0.1.0` released 2026-12-24 as **not production-ready** (accepted risks and gaps in `reports/final_verification.md`) |
| Roadmap | [ROADMAP.md](../ROADMAP.md) |
| Evidence index | [reports/README.md](../reports/README.md) |

## Problem

Running agents reliably is a platform problem, not a prompt problem. A useful runtime must
launch the same packaged agent on demand or from a trigger, preserve an auditable history,
enforce limits, survive worker failure, and make one version comparable with another.

This project builds that platform in vertical, measurable slices. A deterministic in-process
runner exercises the M1 control plane; it is not presented as a real agent workload. A real
workload (`rag-banking-assistant`) is used after the platform interfaces are stable.

## Product goals

1. Offer one versioned run contract across API, cron, webhook and chat triggers.
2. Make run state durable and explicit; never report success from log text alone.
3. Isolate execution and workspace state from the control plane.
4. Enforce tool policy, approval, timeout and model-cost limits before an action runs.
5. Expose every run as structured events and comparable operational data.
6. Demonstrate improvement with reproducible benchmarks, load tests and failure injection.

## Non-goals

- Building another chat UI, vector store, fine-tuning pipeline or generic agent framework.
- Claiming production readiness before load, recovery, security and deployment evidence exists.
- Implementing a container orchestrator, distributed consensus store or multi-cloud control plane.
- Hiding external dependencies behind mocks in production configuration.
- Adding Kubernetes, a UI or a new infrastructure dependency before its milestone requires it.

## Milestone sequence

| Milestone | Deliverable | Main proof |
|---|---|---|
| [M1](milestones/M1-foundation.md) | Durable run API, queue, worker, state machine | contract tests, idempotency, retry/timeout/cancel |
| [M2](milestones/M2-sandbox-workspace.md) | Isolated runner and content-addressed workspace | security tests and 20k–50k-file benchmark |
| [M3](milestones/M3-scheduler-observability-recovery.md) | Triggers, events, observability, recovery | load report and worker-kill recovery report |
| [M4](milestones/M4-mcp-gateway-policy.md) | MCP gateway, policy, budgets, audit | adversarial matrix and audit evidence |
| [M5](milestones/M5-version-diff-console.md) | Version comparison and web console | golden-set diff and Playwright tests |
| [M6](milestones/M6-production-delivery.md) | Reproducible deployment and handoff | clean-start, rollback, runbook, final verification |

## Measurable completion bar

The platform is complete as a scoped system when all of these are demonstrated:

- 30–50 concurrent runs with API p95 at or below the recorded target and zero silent run loss.
- A killed worker cannot turn an unfinished run into a false success; recovery is measured.
- Snapshot/restore is benchmarked against naive copy and tar on 20k+ files with profiling data.
- Tool calls are policy-checked and budgeted; dangerous or unauthorized actions have tests.
- Two real versions of `rag-banking-assistant` produce a persisted, explainable diff.
- A new contributor can run the documented setup from a clean checkout.

## Architecture boundaries

- **API/control plane:** run creation, idempotency, query, cancellation, policy decisions.
- **Persistence:** PostgreSQL is the source of truth for run state and history.
- **Queue:** Redis transports identifiers, never the authoritative run state.
- **Worker:** claims work, updates heartbeats, executes bounded tasks and records outcomes.
- **Sandbox:** starts in M2; the API process must not execute untrusted tools directly.
- **Workspace store:** starts in M2; content addressing and manifests are versioned contracts.
- **Console:** read-only client of public APIs; it receives no privileged database access.

## Evidence before claims

A README claim is allowed only after its supporting report is committed. `p95`, `recovery` and
`speedup` are measured results, not adjectives. Any test skipped because a dependency is absent
is reported as unverified rather than treated as passing. [`CLAIMS_REGISTER.md`](CLAIMS_REGISTER.md)
lists every claim and its state.
