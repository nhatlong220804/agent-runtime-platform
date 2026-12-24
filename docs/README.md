# Documentation Map

Start here to understand the platform, its contracts and the evidence behind its claims.

## Reading order

| # | Document | Why read it |
|---|---|---|
| 1 | [README.md](../README.md) | What this is, current status, measured results at a glance |
| 2 | [architecture.md](architecture.md) | Components, lifecycle, data invariants, sandbox boundary, trust zones |
| 3 | [design_notes.md](design_notes.md) | Living notes (in Vietnamese, English technical terms kept with bilingual explanations): architectural patterns and production considerations (cold start, isolation depth, observability scope) with an update log |
| 4 | [case_study.md](case_study.md) | Decisions, trade-offs and bugs found while building M1–M2 |
| 5 | [ROADMAP.md](../ROADMAP.md) | Principles, milestones, current focus, non-goals |
| 6 | [PROJECT_CHARTER.md](PROJECT_CHARTER.md) | Problem, product goals, completion bar, boundaries |
| 6 | [STATUS.md](STATUS.md) | What is true right now and what is next |
| 7 | [milestones/M1](milestones/M1-foundation.md) ... [M6](milestones/M6-production-delivery.md), [M7](milestones/M7-transparent-agent.md) | Plans per milestone: tasks, gates, evidence, review lens |
| 8 | [design/001](design/001-runtime.md) ... [006](design/006-production-delivery.md), [007](design/007-transparent-llm-agent.md) | Spec-first design per milestone: contracts, data, failure modes |
| 9 | [adr/](adr/) | Decisions with alternatives, consequences and revisit triggers |
| 10 | [reports/README.md](../reports/README.md) | Evidence index: measured, in progress, not started |
| 11 | [bug_log.md](bug_log.md) | Real defects and test failures found during implementation |
| [sessions/M1.md](sessions/M1.md) … [sessions/M6.md](sessions/M6.md) | Per-milestone work logs: one chronological entry per work session (separated by `---`) with results, problems/fixes, progress and predicted next |

## Work logs (per milestone)

| Milestone | Work log | Status |
|---|---|---|
| M1 Durable run foundation | [sessions/M1.md](sessions/M1.md) | complete (gate passed) |
| M2 Sandbox + workspace | [sessions/M2.md](sessions/M2.md) | complete (gate passed, 14/14) |
| M3 Triggers, observability, recovery | [sessions/M3.md](sessions/M3.md) | complete — gate passed 8/8 (17/17 tasks) |
| M4 MCP gateway, policy, budgets | [sessions/M4.md](sessions/M4.md) | complete - gate passed 7/7 (17/17 tasks) |
| M5 Version diff + console | [sessions/M5.md](sessions/M5.md) | complete - gate passed 8/8 (13/13 tasks) |
| M6 Delivery and operations | [sessions/M6.md](sessions/M6.md) | complete - gate passed 10/10 (13/13 tasks; release `v0.1.0` published; runbook, rollback, threat/design review, README, demo, final verification, release notes) |
| M7 Transparent LLM agent demo | [sessions/M7.md](sessions/M7.md) | complete - 5/5 slices, unreleased demo layer (2026-12-25; `/agent` live trace, real `gpt-6.2-sol` run, `reports/m7-agent-demo.md`) |

Each file appends one entry per work session separated by a horizontal rule (`---`); entries are
not renumbered or rewritten when later sessions change the picture.

## Engineering standards

| Document | Content |
|---|---|
| [CONSTRAINTS.md](CONSTRAINTS.md) | Stack and durability defaults, bounds, local environment reality |
| [ENGINEERING_BAR.md](ENGINEERING_BAR.md) | Evidence expected per change and the four layers beyond the happy path |
| [REVIEW_RUBRIC.md](REVIEW_RUBRIC.md) | Review dimensions, scale and per-milestone gate expectations |
| [TEST_STRATEGY.md](TEST_STRATEGY.md) | Test layers and required gates |
| [SECURITY_BASELINE.md](SECURITY_BASELINE.md) | Trust zones, secrets and sandbox baseline |
| [THREAT_MODEL.md](THREAT_MODEL.md) | Threats, mitigations and status per threat |
| [OBSERVABILITY_AND_EVIDENCE.md](OBSERVABILITY_AND_EVIDENCE.md) | Event contract, metrics and report format |
| [REPORT_TEMPLATE.md](REPORT_TEMPLATE.md) | Mandatory report structure (Measured / Worse / Decision / Next) |

## Working documents

| Document | Used for |
|---|---|
| [STATUS.md](STATUS.md) | Single source of truth for progress; updated with evidence |
| [TASK_BOARD.md](TASK_BOARD.md) | Every task M1-T01 ... M6-T13 with status |
| [CLAIMS_REGISTER.md](CLAIMS_REGISTER.md) | Every README/docs claim mapped to a report; blocks unsupported numbers |
| [ENVIRONMENT_MATRIX.md](ENVIRONMENT_MATRIX.md) | What is verified where (local Windows, CI Linux, compose, kind) |
| [RISK_REGISTER.md](RISK_REGISTER.md) | Risks, mitigations, early signals |
| [GLOSSARY.md](GLOSSARY.md) | Shared vocabulary (run, attempt, lease, fence, manifest, regression...) |
| [SLO.md](SLO.md) | complete (M6-T07): S-01..S-10 measured values or explicit unmeasured gaps; S-03 POST p95 missed target kept visible |
| [RUNBOOK.md](RUNBOOK.md) | verified sections 1-14 (M6-T08: 1-8, 11-14; M6-T09: 9-10 rollback; `reports/release_review.md` §1) |
| [DEMO_SCRIPT.md](DEMO_SCRIPT.md) | 60-90 s demo script + recorded artifact (M6-T11/T12): `demo/demo.mp4` 87.6 s, linked from README; real run, failure/recovery, policy denial, version diff |
| [../CONTRIBUTING.md](../CONTRIBUTING.md) | Local setup, change checklist, commit/PR rules |
| [../SECURITY.md](../SECURITY.md) | Vulnerability reporting and current security model |

## Design documents (spec-first)

| Document | Milestone | Status |
|---|---|---|
| [design/000-design-template.md](design/000-design-template.md) | template | - |
| [design/001-runtime.md](design/001-runtime.md) | M1 | implemented and verified |
| [design/002-sandbox-workspace.md](design/002-sandbox-workspace.md) | M2 | implemented and verified (gate passed) |
| [design/003-scheduler-observability-recovery.md](design/003-scheduler-observability-recovery.md) | M3 | implemented and verified (M3-T17; Spec vs reality filled) |
| [design/004-mcp-gateway-policy.md](design/004-mcp-gateway-policy.md) | M4 | complete (M4-T17; Spec vs reality filled; gate 7/7) |
| [design/005-version-diff-console.md](design/005-version-diff-console.md) | M5 | complete (M5-T13; Spec vs reality filled; gate 8/8) |
| [design/006-production-delivery.md](design/006-production-delivery.md) | M6 | complete - gate passed 10/10 (M6-T01..T13; 13/13; Spec vs reality filled) |
| [design/007-transparent-llm-agent.md](design/007-transparent-llm-agent.md) | M7 | complete - demo layer 5/5 slices (Spec vs reality filled; not production-ready) |
| [diagrams/architecture-overview.html](diagrams/architecture-overview.html) | M4 docs | supplementary Diagram Design HTML/SVG overview (additive; Mermaid remains living source; see [diagrams/README.md](diagrams/README.md)) |

## ADRs (decisions)

| ADR | Status | Decision |
|---|---|---|
| [001-foundation-stack](adr/001-foundation-stack.md) | accepted | PostgreSQL authoritative; Redis/RQ dispatch only |
| [002-content-addressed-workspace](adr/002-content-addressed-workspace.md) | accepted (M2) | Content-addressed blobs + versioned manifest; copy/tar baselines |
| [003-sandbox-isolation](adr/003-sandbox-isolation.md) | accepted (M2) | Per-run non-root Docker container; per-attempt bind workspace; socket never exposed to agents |
| [004-trigger-identity-and-schedule](adr/004-trigger-identity-and-schedule.md) | accepted (M3-T17) | Advisory lock + deterministic trigger key; missed slots skipped |
| [005-recovery-fencing](adr/005-recovery-fencing.md) | accepted (M3-T17) | Per-attempt lease token guards every write |
| [006-policy-and-approval](adr/006-policy-and-approval.md) | accepted (M4-T17) | Deterministic policy order; attempt-bound one-time approvals; budgets |
| [011-transparent-llm-agent](adr/011-transparent-llm-agent.md) | accepted (M7) | OpenAI-compatible chat provider + bounded LLM runner, tool calls via ToolGateway, trace events + `/agent` SSE |
| [007-observability-standard](adr/007-observability-standard.md) | accepted (M3-T17) | OTel trace per attempt; low-cardinality Prometheus; JSON logs |
| [008-diff-semantics](adr/008-diff-semantics.md) | accepted (M5-T13) | Paired fixtures; explicit unknown; no unjustified significance |
| [009-console-stack](adr/009-console-stack.md) | accepted (M5-T13) | React + TS + Vite static read-only console |
| [010-deployment-and-ci](adr/010-deployment-and-ci.md) | proposed | Compose first, kind for delivery, split CI gates |

## Status vocabulary

| Where | Values |
|---|---|
| Milestone `Status` | `not started`, `design accepted; implementation not started`, `in progress`, `blocked by ...`, `gate passed` |
| Design `Status` | `draft` → `accepted` → `implemented` → `superseded` |
| ADR `Status` | `proposed` → `accepted` → `superseded by NNN` |
| Task in TASK_BOARD | `todo`, `in progress`, `blocked`, `done`, `cut` |
| Report | `not started`, `in progress`, `complete` |
| Claim in CLAIMS_REGISTER | `unmeasured`, `measured (report link)`, `not claimed` |

## Update rules

- Status changes only with evidence: a task is `done` when its milestone checklist line has a
  test/command/report behind it. Never from memory.
- `STATUS.md` says what is true *today*. Update it before you stop working, even partially.
- A number may enter the README only when it appears in a committed report.
- A design/ADR decision that changes during implementation is recorded in its `Spec vs reality`
  or superseded by a new ADR — history is not rewritten to look tidy.
- When behaviour or docs change, update `STATUS.md`, `TASK_BOARD.md`, the relevant report and
  `CHANGELOG.md`.
