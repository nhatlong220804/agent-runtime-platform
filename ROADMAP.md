# Roadmap

The platform is built in vertical, measurable slices. Each milestone has a design doc, an
acceptance gate, a test matrix and a report; a milestone is complete only when the gate passes
with evidence. The live board is [`docs/STATUS.md`](docs/STATUS.md) and the task list is
[`docs/TASK_BOARD.md`](docs/TASK_BOARD.md).

## Principles

1. **State is durable and explicit.** PostgreSQL is the source of truth for runs and events;
   queues transport identifiers, not facts.
2. **One writer per transition.** Every state change is a guarded update on status and version;
   a stale writer affects zero rows and emits no conflicting event.
3. **Isolation before capability.** Untrusted workloads run in bounded containers before
   triggers, tools or consoles are added.
4. **Correctness before speed.** Benchmarks run only after a restore is byte-equivalent and path
   safe; performance claims name the baseline, dataset, cache state and hardware.
5. **Numbers need artifacts.** A number enters the README only after a committed report contains
   it and a command reproduces it (`docs/CLAIMS_REGISTER.md`).
6. **No silent drift.** Designs and ADRs carry a `Spec vs reality` record; limitations are
   stated where readers will see them.

## Milestones

| Milestone | Objective | Main evidence | Status |
|---|---|---|---|
| [M1 — Durable run foundation](docs/milestones/M1-foundation.md) | Idempotent run API → PostgreSQL → Redis/RQ → worker lifecycle | 80 unit/API + 12 integration tests, compose smoke, [`m1-verification.md`](reports/m1-verification.md) | **complete** |
| [M2 - Sandbox + workspace](docs/milestones/M2-sandbox-workspace.md) | Isolated per-run execution and a fast, correct content-addressed workspace store | 17 Docker integration tests, manifest v1 + blob store/restore + fixtures, T09 pilot, T10 generator/harness/matrix commands, T11 cProfile/py-spy + ~2x path fix, T12 full 20k–50k matrix + complete [`snapshot_benchmark.md`](reports/snapshot_benchmark.md) (tar fastest; incremental warm snapshot 31–35% faster than copy but slower than tar; target not met, no speedup claim) | **in progress** (12/14 tasks) |
| [M3 — Triggers, observability, recovery](docs/milestones/M3-scheduler-observability-recovery.md) | Cron/webhook/chat triggers, event stream, traces/metrics/logs, attempt-token fencing and crash recovery | load, chaos and event-query reports | not started |
| [M4 — MCP gateway, policy, budgets](docs/milestones/M4-mcp-gateway-policy.md) | Governed tool calls with deny-by-default policy, one-time approvals and token/cost budgets | adversarial matrix, audit sample, cost report | not started |
| [M5 — Version diff + console](docs/milestones/M5-version-diff-console.md) | Paired comparison of two agent versions and a read-only React/TypeScript console | golden-set diff and Playwright report | not started |
| [M6 — Delivery and operations](docs/milestones/M6-production-delivery.md) | Reproducible deployment, SLO, runbook, rollback drill and release evidence | clean-start, final verification and release review reports | not started |

## Current focus (M2)

Done: environment record, sandbox contract + Docker runner, isolation controls asserted from
`docker inspect`, bounded stdout/stderr capture, SIGTERM → grace → SIGKILL timeout, deterministic
workspace manifest schema v1, content-addressed blob store, fail-closed snapshot/restore, the
restore fixture/property suite, and optimisation candidates (single-pass ingest, parallel jobs,
incremental warm, direct staging restore) compared in a 1,500-file T09 pilot, plus the
deterministic dataset generator/harness and full-matrix commands (T10), plus cProfile/py-spy
profiling that found pathlib/repeated-mkdir overhead and a ~2x path fix (T11; packing excluded
from profile evidence), and the full 20k/50k × dupes 0/30/70% matrix + report (T12; no
speedup target met; losses documented).

Next: wiring `RUNNER=sandbox` into the worker/API (T13) and M2 gate close-out (T14).

## Non-goals

- Another chat UI, vector store, fine-tuning pipeline or generic agent framework.
- A container orchestrator, distributed consensus store or multi-cloud control plane.
- Kubernetes, a browser console or a new infrastructure dependency before the milestone that
  needs it.
- Production-readiness, high-availability or exactly-once claims without measured evidence.
