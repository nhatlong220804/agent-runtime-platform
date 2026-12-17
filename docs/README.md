# Documentation map

Start here if you are reviewing this repository for the first time, or if you are about to
implement the next slice.

## Reading order for a reviewer

| # | Document | Why read it |
|---|---|---|
| 1 | [README.md](../README.md) | What this is, current status, 30-second overview |
| 2 | [ROADMAP.md](../ROADMAP.md) | Strategy, architecture, milestones, targets |
| 3 | [PROJECT_CHARTER.md](PROJECT_CHARTER.md) | Problem, goals, non-goals, measurable completion bar |
| 4 | [NVIDIA_ENGINEERING_BAR.md](NVIDIA_ENGINEERING_BAR.md) | How the JD is turned into reviewable evidence |
| 5 | [REVIEW_RUBRIC.md](REVIEW_RUBRIC.md) | How each milestone will be scored from an NVIDIA reviewer's lens |
| 6 | [STATUS.md](STATUS.md) | Where we are right now, truthfully |
| 7-12 | [milestones/M1](milestones/M1-foundation.md) ... [M6](milestones/M6-production-delivery.md) | Detailed plan per milestone: tasks, gates, evidence, review lens |
| 13 | [design/001](design/001-runtime.md) ... [006](design/006-production-delivery.md) | Spec-first design per milestone: contracts, data, failure modes |
| 14 | [adr/](adr/) | Decisions with alternatives, consequences, revisit triggers |
| 15 | [reports/README.md](../reports/README.md) | The evidence index: what is measured, what is not yet |

## Working documents (used every session)

| Document | Used for |
|---|---|
| [STATUS.md](STATUS.md) | Single source of truth for progress; updated at the end of every session |
| [TASK_BOARD.md](TASK_BOARD.md) | Every task M1-T01 ... M6-T13 with status; pick the top unblocked task |
| [WORKFLOW.md](WORKFLOW.md) | Session loop, branch/commit/PR rules, when to stop and ask |
| [RISK_REGISTER.md](RISK_REGISTER.md) | Risks, mitigations, early signals, owners |
| [CLAIMS_REGISTER.md](CLAIMS_REGISTER.md) | Every CV/README claim mapped to a report; blocks unsupported numbers |
| [ENVIRONMENT_MATRIX.md](ENVIRONMENT_MATRIX.md) | What is verified where (local Windows, CI Linux, compose, kind) |
| [REPORT_TEMPLATE.md](REPORT_TEMPLATE.md) | Mandatory structure for every report |
| [INTERVIEW_PREP.md](INTERVIEW_PREP.md) | Interview prompts per milestone with short answer outlines |
| [GLOSSARY.md](GLOSSARY.md) | Shared vocabulary (run, attempt, lease, fence, manifest, regression...) |
| [SLO.md](SLO.md) | Draft SLO and alert candidates, filled from measured reports in M6 |
| [RUNBOOK.md](RUNBOOK.md) | Operational runbook (draft; commands verified in M6) |
| [THREAT_MODEL.md](THREAT_MODEL.md) | Trust zones, threats, mitigations, status per threat |

## Constraints and standards

| Document | Content |
|---|---|
| [CONSTRAINTS.md](CONSTRAINTS.md) | Binding engineering defaults (stack, durability rules, M1 limits, local reality) |
| [TEST_STRATEGY.md](TEST_STRATEGY.md) | Test layers and required gates |
| [SECURITY_BASELINE.md](SECURITY_BASELINE.md) | Trust zones, secrets, sandbox baseline |
| [OBSERVABILITY_AND_EVIDENCE.md](OBSERVABILITY_AND_EVIDENCE.md) | Event contract, metrics, required report format, proof inventory |
| [WORKING_RULES.md](WORKING_RULES.md) | Before/during/after milestone rules; stop conditions |
| [PROJECT_CHARTER.md](PROJECT_CHARTER.md) | Scope bar and measurable completion bar |

## Design documents (spec-first)

| Document | Milestone | Status |
|---|---|---|
| [design/000-design-template.md](design/000-design-template.md) | template | — |
| [design/001-runtime.md](design/001-runtime.md) | M1 | design accepted; implementation not started |
| [design/002-sandbox-workspace.md](design/002-sandbox-workspace.md) | M2 | draft (design complete) |
| [design/003-scheduler-observability-recovery.md](design/003-scheduler-observability-recovery.md) | M3 | draft (design complete) |
| [design/004-mcp-gateway-policy.md](design/004-mcp-gateway-policy.md) | M4 | draft (design complete) |
| [design/005-version-diff-console.md](design/005-version-diff-console.md) | M5 | draft (design complete) |
| [design/006-production-delivery.md](design/006-production-delivery.md) | M6 | draft (design complete) |

## ADRs (decisions)

| ADR | Status | Decision |
|---|---|---|
| [001-foundation-stack](adr/001-foundation-stack.md) | accepted | PostgreSQL authoritative; Redis/RQ dispatch only |
| [002-content-addressed-workspace](adr/002-content-addressed-workspace.md) | proposed | Content-addressed blobs + versioned manifest; copy/tar as baselines |
| [003-sandbox-isolation](adr/003-sandbox-isolation.md) | proposed | Per-run non-root Docker container; socket never exposed to agents |
| [004-trigger-identity-and-schedule](adr/004-trigger-identity-and-schedule.md) | proposed | Advisory lock + deterministic trigger key; missed slots skipped |
| [005-recovery-fencing](adr/005-recovery-fencing.md) | proposed | Per-attempt lease token guards every write |
| [006-policy-and-approval](adr/006-policy-and-approval.md) | proposed | Deterministic policy order; attempt-bound one-time approvals; budgets |
| [007-observability-standard](adr/007-observability-standard.md) | proposed | OTel trace per attempt; low-cardinality Prometheus; JSON logs |
| [008-diff-semantics](adr/008-diff-semantics.md) | proposed | Paired fixtures; explicit unknown; no unjustified significance |
| [009-console-stack](adr/009-console-stack.md) | proposed | React + TS + Vite static read-only console |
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
- A number may enter README or a CV bullet only when it appears in a committed report.
- A design/ADR decision that changes during implementation is recorded in its `Spec vs reality`
  or superseded by a new ADR — history is not rewritten to look tidy.
- Every session: update `STATUS.md`, tick/annotate `TASK_BOARD.md`, add a `CHANGELOG.md` line if
  user-visible behaviour or docs changed.
