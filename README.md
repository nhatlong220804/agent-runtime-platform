# Agent Runtime Platform

A shared platform for running AI agents reliably: package an agent once, run it from an API, a
cron schedule or a webhook, each run in its own isolated environment, with durable state, crash
recovery, governed tool calls (MCP), budgets, observability and a version diff with a small web
console.

Built as a portfolio project targeting the **NVIDIA Software Engineer Intern, AI Agent Platform
(Summer 2027)** job description, and as a junior backend / AI-platform work sample.

> **Status (2026-12-17): design complete, implementation not started.**
> This repository currently contains design documents, ADRs, working docs and empty report
> placeholders — **no application code, no tests and no measured results yet**. See
> [`docs/STATUS.md`](docs/STATUS.md) for the truthful progress board. Nothing here is
> production-ready.

## Why this project

Running an agent reliably is a platform problem, not a prompt problem: the same packaged agent
must run on a schedule, on demand or from chat; every run must be isolated; state must survive a
worker crash; tool calls must be governed; one version must be comparable with another. This is
the problem described in the target JD ("AI agents are moving from demos to daily engineering
work, and running them reliably and safely at scale is a hard systems problem").

It also maps directly to the JD's intern projects:

| JD intern project | Milestone | Deliverable |
|---|---|---|
| Speed up how agents save and restore their working files (profile, benchmark on tens of thousands of files) | M2 | Content-addressed workspace snapshot/restore + measured benchmark vs copy/tar; profiling evidence |
| Compare runs of two agent versions (outcomes, duration, cost, regressions) — API + console view | M5 | Diff job + paired fixture comparison + React/TypeScript console |
| Run status view (blocked / failed / healthy) with activity log — API + tests | M3 + M5 | Event stream + SSE + run timeline in console |

## Architecture (target)

```
Client/API/Webhook/Cron/Chat
            │
      Control Plane — FastAPI + PostgreSQL + Redis queue
      (runs, events, agent_versions, tools, artifacts, approvals)
            │
      Worker + Scheduler + Reaper
      queued → running → blocked → failed / succeeded / cancelled
      retry/backoff · idempotency · cancel · timeout · crash recovery (attempt-token fencing)
            │
      Sandbox Runner — Docker container per run
      non-root · resource limits · read-only rootfs · temp workspace · network none · egress policy (M4)
            │
      Workspace Store — content-addressed
      snapshot/restore: manifest + dedup + parallel streaming + packing (measured)
            │
      Agent + MCP Tool Gateway + Model Gateway
      schema validation · allowlist · approval gate · timeout · token/cost budget · audit log
            │
      Observability — OpenTelemetry trace per attempt · Prometheus metrics · JSON logs · SSE
            │
      React/TypeScript Console — run status · activity log · version diff · regressions
```

Key decisions (see ADRs): PostgreSQL is the authoritative run state and Redis/RQ only carries run
ids; every attempt is fenced by an attempt token; a content-addressed workspace store backs
snapshot/restore; every tool call goes through one gateway with deterministic, deny-by-default
policy and attempt-bound one-time approvals; the console is a static read-only client.

## Milestones

| Milestone | Objective | Status |
|---|---|---|
| [M1 Foundation](docs/milestones/M1-foundation.md) | Durable, idempotent runs through API → PostgreSQL → Redis → worker | design accepted; implementation not started |
| [M2 Sandbox + workspace](docs/milestones/M2-sandbox-workspace.md) | Isolated per-run execution + measured content-addressed snapshot/restore | not started |
| [M3 Triggers + observability + recovery](docs/milestones/M3-scheduler-observability-recovery.md) | Cron/webhook/chat triggers, event stream, traces/metrics, crash recovery | not started |
| [M4 MCP gateway + policy + budgets](docs/milestones/M4-mcp-gateway-policy.md) | Governed MCP tools, approvals, token/cost budgets, audit | not started |
| [M5 Version diff + console](docs/milestones/M5-version-diff-console.md) | Paired version comparison API + React/TypeScript console | not started |
| [M6 Delivery + operations](docs/milestones/M6-production-delivery.md) | Reproducible deploy, SLO, runbook, rollback drill, release evidence | not started |

## Documentation

Full map: [`docs/README.md`](docs/README.md).

| Start with | What it gives you |
|---|---|
| [`ROADMAP.md`](ROADMAP.md) | Strategy, architecture, milestones, targets |
| [`docs/PROJECT_CHARTER.md`](docs/PROJECT_CHARTER.md) | Problem, goals, non-goals, measurable completion bar |
| [`docs/NVIDIA_ENGINEERING_BAR.md`](docs/NVIDIA_ENGINEERING_BAR.md) + [`docs/REVIEW_RUBRIC.md`](docs/REVIEW_RUBRIC.md) | JD-to-proof matrix, intern-plus-one rule, reviewer scoring rubric |
| [`docs/CONSTRAINTS.md`](docs/CONSTRAINTS.md) | Binding engineering defaults and local-environment reality |
| [`docs/STATUS.md`](docs/STATUS.md) + [`docs/TASK_BOARD.md`](docs/TASK_BOARD.md) | Truthful progress + every task M1-T01 … M6-T13 |
| [`docs/WORKFLOW.md`](docs/WORKFLOW.md) | Session loop, commit/PR rules, definition of ready/done, when to stop and ask |
| Designs [`001`](docs/design/001-runtime.md) … [`006`](docs/design/006-production-delivery.md) | Spec-first contracts, data models, failure modes |
| ADRs [`docs/adr/`](docs/adr/) | Decisions with alternatives, consequences, revisit triggers |
| [`docs/RISK_REGISTER.md`](docs/RISK_REGISTER.md), [`CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md), [`ENVIRONMENT_MATRIX.md`](docs/ENVIRONMENT_MATRIX.md) | What can go wrong; which number may be claimed; what is verified where |
| [`docs/INTERVIEW_PREP.md`](docs/INTERVIEW_PREP.md) | Interview prompts with answer outlines per milestone |
| [`reports/README.md`](reports/README.md) | Evidence index — every report's question and status (all `not started`) |

## Repository layout

```text
README.md                 this file
ROADMAP.md                strategy, architecture, milestones, targets
CHANGELOG.md
docs/                     charter, constraints, designs, ADRs, milestones, working docs, templates
  design/                 000 template + 001-runtime … 006-production-delivery
  adr/                    000 template + 001 (accepted) … 010 (proposed)
  milestones/             M1-foundation … M6-production-delivery
reports/                  evidence index + (as milestones complete) one report per measured claim
.github/                  PR template; CI workflows arrive with M1
src/ tests/ scripts/      to be created in M1 onward — not present yet
```

## How evidence works here

- Every milestone has an acceptance gate, a test matrix, a report with measured numbers, and a
  "NVIDIA reviewer lens" section describing what would be rejected.
- A number may appear in README/a CV/interview only after it is in a committed report
  ([`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md)). Until then it is `unmeasured`.
- Design docs and ADRs carry a **Spec vs reality** section filled after implementation; history is
  not rewritten to look tidy.
- Status changes only with evidence ([`docs/WORKFLOW.md`](docs/WORKFLOW.md) §Definition of Done).

## Known limitations (current)

There is no implementation yet, so every capability above is a plan. Once milestones complete,
remaining limitations are listed here and in `reports/release_review.md`; explicitly **not**
claimed: production readiness, high availability, exactly-once execution, or performance beyond
what a report measured.

## License

MIT — see [LICENSE](LICENSE).
