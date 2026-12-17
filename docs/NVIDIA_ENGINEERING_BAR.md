# NVIDIA Engineering Bar

This document converts the AI Agent Platform internship description into reviewable evidence.
The goal is not to name every technology in the JD. It is to demonstrate that an intern can
own a scoped backend project from interface design through a measured release.

## JD-to-proof matrix

| Hiring signal | Minimum evidence | Stronger evidence we target |
|---|---|---|
| Python, data structures, algorithms | typed modules, deterministic state transitions, tests | complexity notes for queue, event pagination, dedup, and diff paths |
| REST APIs and relational databases | versioned request/response models, migrations, indexes | transaction boundaries, pagination, concurrency and failure tests |
| Concurrency | bounded workers and timeouts | competing-worker test, idempotent retry, cancellation during execution |
| Linux and Git | reproducible commands, useful history | service logs, signal handling, clean setup on a Linux runner |
| Docker/Kubernetes | API/worker dependencies run together | non-root images, healthchecks, compose smoke test, manifests later |
| Backend project/internship | working API and tests | queue-backed vertical slice with real PostgreSQL/Redis integration |
| Agent/tool-calling interest | versioned input contract | MCP registration, permissions, approvals, budget enforcement |
| Performance profiling | benchmark harness | flame/profile evidence, baselines, percentile and workload details |
| Metrics/tracing/logging | structured run events | correlated traces, usable run timeline, queryable error taxonomy |
| React/TypeScript | small functional console | accessible diff/log views with Playwright coverage |
| Ownership and written design | design doc and ADRs | explicit rejected options, failure table, spec-vs-reality updates |

## The intern-plus-one level

Each milestone must contain all four layers below. A feature with only layer 1 is a tutorial.

1. **Core:** the behavior works through the public contract.
2. **Correctness:** normal, boundary, concurrent, and failure cases have tests.
3. **Operations:** limits, logs, rollback/recovery, and a human runbook are explicit.
4. **Measurement:** a reproducible result supports the design choice and the résumé claim.

## Depth without scope inflation

Prefer one difficult property over three shallow integrations:

- durable retry over five trigger types;
- measured file-deduplication over adding an object-storage SDK;
- enforced tool approval over another decorative dashboard page;
- readable run history over aggregate charts with no diagnostic value.

New dependencies require an ADR entry answering: what failure does it solve, what is the
operating cost, what was rejected, and how can it be removed?

## Review questions a strong repository must answer

1. Where is the authoritative run state when Redis is restarted?
2. What happens when two clients submit the same idempotency key concurrently?
3. Can a timeout and a cancellation race produce two terminal events?
4. What evidence proves that a retry did not execute a non-idempotent side effect twice?
5. How does an operator distinguish queued, blocked, timed-out, and permanently failed work?
6. What happens to logs and audit records when the worker dies?
7. Can the console bypass policy or access the database directly?
8. Which benchmark baseline was used, and was the cache cold or warm?
9. Where are rejected design alternatives recorded?
10. Which planned property remains unverified or unmeasured?

## Professional communication

- README and design docs use direct technical English and identify limitations.
- PR descriptions state measured behavior, changes, regressions, and next action.
- No claim of scale, safety, or production readiness without an artifact.
- Demo narration explains one design decision and one failure, not only the happy path.
