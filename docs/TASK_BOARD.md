# Task Board

Every task from [M1](milestones/M1-foundation.md) to [M6](milestones/M6-production-delivery.md)
in one place. Pick the top unblocked `todo` task, do it, update this file and `STATUS.md`.

**Legend:** `todo` · `in progress` · `done` · `cut` (with reason) · `blocked` (with dependency).
A task becomes `done` only when its "done when" criteria have evidence: a test, command output,
or a report line.

> M1 complete (21/21, gate passed - `reports/m1-verification.md`); M2 complete (14/14, gate
> passed - `reports/m2-environment.md`, `snapshot_benchmark.md`, `sandbox_security.md`); M3
> complete (17/17, gate passed - `reports/load_test.md`, `event_query.md`, `chaos.md`,
> `m3-observability.md`); M4 complete (17/17, gate passed - `reports/policy_adversarial.md`,
> `model_cost.md`); M5 complete (13/13, gate passed - `reports/version_diff.md`,
> `console_e2e.md`). M6 complete (M6-T01..T13 done; 13/13 tasks; gate 10/10 passed; 15/15 gate
> reports complete; supporting `reports/image_audit.md`, `reports/k8s_apply.md`, `reports/ci_gates.md`,
> `reports/heavy_ci.md`, `reports/runbook_exercise.md`, `reports/m4-audit_sample.md`). Release
> `v0.1.0` tagged and published (workflow run `51583902850` success; assets + SHA256SUMS verified; not production-ready; known gaps in reports).

## M1 — Durable run foundation (21 tasks)

| ID | Slice | Task | Depends | Status |
|---|---|---|---|---|
| M1-T01 | S0 Setup | Repo skeleton, pyproject, ruff, pytest, env names, task.ps1, fix design status | — | done |
| M1-T02 | S1 Domain | Status enum + transition table + InvalidTransition | T01 | done |
| M1-T03 | S1 Domain | Typed Run/Input validation bounds | T01 | done |
| M1-T04 | S1 Domain | Retry/timeout math with injectable UTC clock | T01 | done |
| M1-T05 | S1 Domain | Canonical request fingerprint | T01 | done |
| M1-T06 | S2 Persistence | SQLAlchemy models, indexes, Alembic migration | T02,T03 | done |
| M1-T07 | S2 Persistence | Repository: transactional create, guarded update, events | T06 | done |
| M1-T08 | S2 Persistence | In-memory repository adapter (lock) | T07 | done |
| M1-T09 | S2 Persistence | PostgreSQL integration tests (constraints, races) | T07 | done |
| M1-T10 | S3 Service | Create/replay idempotency 201/200/409 | T05,T07 | done |
| M1-T11 | S3 Service | Cancel semantics (queued/running/terminal) | T02,T07 | done |
| M1-T12 | S3 Service | Query: filters, order, bounded pagination, 404s | T07 | done |
| M1-T13 | S4 API | FastAPI app factory, routes, error mapping, health | T10,T11,T12 | done |
| M1-T14 | S5 Runtime | Env config, RQ adapter, worker entrypoint, 503 path | T13 | done |
| M1-T15 | S4 Worker | Claim, heartbeat, EchoRunner, deadline, cancel checks | T14 | done |
| M1-T16 | S4 Worker | Retry/backoff/exhaustion, terminal-once | T15 | done |
| M1-T17 | S4 Worker | Worker/API unit + race tests (>=20 meaningful) | T15,T16 | done |
| M1-T18 | S5 Runtime | Dockerfile (non-root) + compose (api/worker/pg/redis) | T13 | done |
| M1-T19 | S6 Verify | CI: lint/type + unit/API + integration PG/Redis | T17 | done |
| M1-T20 | S6 Verify | Compose smoke, or documented unverified | T18,T19 | done |
| M1-T21 | S6 Verify | m1-verification report, Spec vs reality, README M1 | T17-T20 | done |

## M2 — Sandbox + workspace benchmark (14 tasks)

| ID | Slice | Task | Depends | Status |
|---|---|---|---|---|
| M2-T01 | S0 Env | Docker environment record `reports/m2-environment.md` | M1 gate | done |
| M2-T02 | S1 Runner | SandboxRunner protocol + exit/timeout/OOM mapping | T01 | done |
| M2-T03 | S1 Isolation | Container controls asserted via docker inspect | T02 | done |
| M2-T04 | S1 Isolation | Bounded stdout/stderr to store refs | T02 | done |
| M2-T05 | S1 Isolation | SIGTERM → grace → SIGKILL path + trap fixture | T02 | done |
| M2-T06 | S2 Format | Manifest v1 schema + determinism + version rejection | T02 | done |
| M2-T07 | S2 Format | Content-addressed blob store (temp+replace, verify) | T06 | done |
| M2-T08 | S2 Correctness | Property/fixture tests: dupes, Unicode, symlink, traversal | T06,T07 | done |
| M2-T09 | S3 Optim | Dedup → parallel → (packing if profiled) → incremental | T08 | done |
| M2-T10 | S4 Bench | Dataset generator + harness (20k/50k, dupes 0/30/70%) | — | done |
| M2-T11 | S4 Bench | cProfile + py-spy evidence on selected path | T09,T10 | done |
| M2-T12 | S4 Bench | `reports/snapshot_benchmark.md` with baselines, losses | T10,T11 | done |
| M2-T13 | S5 Integrate | RUNNER=sandbox wired into M1 worker; M1 suite green | T09 | done |
| M2-T14 | S5 Close | ADR 002/003 accepted; Spec vs reality; reports index | T12,T13 | done |

## M3 — Triggers, observability, recovery (17 tasks)

| ID | Slice | Task | Depends | Status |
|---|---|---|---|---|
| M3-T01 | S1 Triggers | Migration: trigger columns, trigger_key unique, schedules | M2 gate | done |
| M3-T02 | S1 Triggers | Scheduler loop: advisory lock + due select + slot key | T01 | done |
| M3-T03 | S1 Triggers | Cron eval in tz + DST + missed-slot warn | T02 | done |
| M3-T04 | S1 Triggers | Webhook: HMAC, timestamp skew, delivery id dedupe | T01 | done |
| M3-T05 | S1 Triggers | /schedules CRUD + chat trigger path | T01 | done |
| M3-T06 | S2 Events | Cursor after_seq pagination + SSE replay/poll/close | T01 | done |
| M3-T07 | S3 Recovery | Lease columns, attempt_token claim, heartbeat guard | T01 | done |
| M3-T08 | S3 Recovery | Reaper: expired lease → requeue with backoff or fail | T07 | done |
| M3-T09 | S3 Recovery | Zombie worker: stale write rejected, no terminal | T07 | done |
| M3-T10 | S4 Obs | OTel traces + traceparent via RQ meta + in-memory test | T07 | done |
| M3-T11 | S4 Obs | Prometheus metrics + forbidden-label test | T07 | done |
| M3-T12 | S4 Obs | JSON logs + event taxonomy test | T07 | done |
| M3-T13 | S5 Load | Load harness 30/50 concurrent → `reports/load_test.md` | T11,T12 | done |
| M3-T14 | S5 Query | Seed 100k events, bench queries + EXPLAIN → report | T06 | done |
| M3-T15 | S6 Chaos | Worker kill → recovery timeline; zombie immunity | T08,T09 | done |
| M3-T16 | S6 Chaos | Redis restart; duplicate scheduler; DB outage | T08,T11 | done |
| M3-T17 | S6 Close | Reports index, ADR 004/005/007 accepted, Spec vs reality | T13-T16 | done |

## M4 — MCP gateway, policy, budgets (17 tasks)

| ID | Slice | Task | Depends | Status |
|---|---|---|---|---|
| M4-T01 | S0 Design | Lock policy order, reason codes, approval states, budget enums | M3 gate | done |
| M4-T02 | S1 Registry | Migration: mcp_servers, tool_definitions, policy_rules | T01 | done |
| M4-T03 | S1 Registry | Register/discover/list tools; schema hash; health | T02 | done |
| M4-T04 | S1 Registry | ToolAdapter protocol: fake in-process + real MCP stdio | T03 | done |
| M4-T05 | S2 Gateway | POST /tool-calls path: resolve → validate → policy → invoke → audit | T04 | done |
| M4-T06 | S2 Gateway | Result envelope validate, truncate, redact, summary | T05 | done |
| M4-T07 | S3 Policy | Rule matching priority, deny>allow, require_approval, fail-closed | T05 | done |
| M4-T08 | S3 Policy | Approval create → run blocked → events | T07 | done |
| M4-T09 | S3 Policy | Decide API: approve/deny, idempotent, conflict, expire, stale, one-time | T08 | done |
| M4-T10 | S3 Policy | Resume job: same attempt token, persisted step cursor | T09 | done |
| M4-T11 | S4 Budgets | run_budgets, model_calls, pricing version, unknown flag | T10 | done |
| M4-T12 | S4 Budgets | Model gateway pre-check + post-accounting + limits | T11 | done |
| M4-T13 | S5 Workload | Register/call search_policy + query_sql with limits | T06 | done |
| M4-T14 | S5 Workload | Tool-call history + audit endpoint (sanitised) | T05 | done |
| M4-T15 | S6 Adversarial | Full adversarial matrix as named tests + report | T10,T12,T13 | done |
| M4-T16 | S6 Adversarial | Prompt-injection via real search_policy output; no follow-on action | T13 | done |
| M4-T17 | S6 Close | ADR 006 accepted; Spec vs reality; M1-M3 green | T14-T16 | done |

## M5 — Version diff + console (13 tasks)

| ID | Slice | Task | Depends | Status |
|---|---|---|---|---|
| M5-T01 | S1 Registry | Migration: agents, agent_versions, fixture_sets, fixtures, diffs | M4 gate | done |
| M5-T02 | S1 Registry | Version API with config_hash + immutability | T01 | done |
| M5-T03 | S1 Fixtures | Golden-set loader, canonical hash, subset fixture | T01 | done |
| M5-T04 | S2 Diff | Diff job worker: controlled run sets, statuses, failures | T02,T03 | done |
| M5-T05 | S2 Diff | Paired compare, flags, explanation codes, unknown rules | T04 | done |
| M5-T06 | S2 Diff | Provenance + exclusions in GET /diffs/{id}; items pagination | T05 | done |
| M5-T07 | S3 Console | Vite + React + TS scaffold, typed API client, routes, runtime config | T06 | done |
| M5-T08 | S3 Console | Runs list: filters, pagination, badges, loading/empty/error | T07 | done |
| M5-T09 | S3 Console | Run detail: status, error class, ordered timeline, tool calls | T07 | done |
| M5-T10 | S3 Console | Diff view: pick versions, provenance, summary, regressions, per-case | T08 | done |
| M5-T11 | S3 Console | Accessibility pass + axe checks | T09,T10 | done |
| M5-T12 | S4 Compare | Two real rag-banking-assistant versions; >=1 regression or honest negative | T05 | done |
| M5-T13 | S4 Report | version_diff.md, console_e2e.md; ADR 008/009 accepted; Spec vs reality | T11,T12 | done |

## M6 — Delivery, operations, release evidence (13 tasks)

| ID | Slice | Task | Depends | Status |
|---|---|---|---|---|
| M6-T01 | S1 Compose | Final compose: services, migrate job, healthchecks, profiles, named volumes | M5 gate | done |
| M6-T02 | S1 Images | Multi-stage Dockerfile audit: non-root, pinned, no secrets | T01 | done |
| M6-T03 | S2 K8s | deploy/k8s manifests incl. migration Job, probes, resources | T01 | done |
| M6-T04 | S2 K8s | kind/k3s apply verified; commands + report of cluster used | T03 | done |
| M6-T05 | S3 CI | Finalize G1-G5 PR gates | T01 | done |
| M6-T06 | S3 CI | G6 nightly/dispatch heavy jobs + G7 release workflow | T05 | done |
| M6-T07 | S4 SLO | Fill docs/SLO.md from measured numbers; unmeasured labels | M1-M5 reports | done |
| M6-T08 | S4 Runbook | Write + exercise docs/RUNBOOK.md commands | T01 | done |
| M6-T09 | S4 Rollback | Rollback drill: previous tag, readiness, history unchanged | T08 | done |
| M6-T10 | S5 Review | Threat model review; all designs/ADRs updated + accepted | M1-M5 | done |
| M6-T11 | S5 Docs | README limitations/quickstart/links; CHANGELOG; reports index; demo script | T07,T08,T10 | done |
| M6-T12 | S6 Demo | Record 60-90 s demo: run, failure/recovery, policy denial, diff | T11 | done |
| M6-T13 | S6 Release | Final verification matrix, cleanup, tag v0.1.0, release notes | T04,T06,T09,T12 | done |

## Counts

| Milestone | Tasks | Done |
|---|---|---|
| M1 | 21 | 21 |
| M2 | 14 | 14 |
| M3 | 17 | 17 |
| M4 | 17 | 17 |
| M5 | 13 | 13 |
| M6 | 13 | 13 |
| **Total** | **95** | **95** |


## M7 - Transparent LLM Agent Demo (5 tasks, unreleased demo layer)

| ID | Task | Status | Evidence |
|---|---|---|---|
| M7-T01 | OpenAI-compatible chat provider with native tool calling + usage | done | `model/chat.py`, `tests/unit/test_chat_provider.py` (4) |
| M7-T02 | `LlmAgentRunner` + trace events + `AgentInput` + `RUNNER=auto\|llm` | done | `worker/llm_runner.py`, `tests/unit/test_llm_agent_runner.py` (4), `tests/api/test_agent_input_api.py` (2), `tests/integration/test_llm_trace_postgres.py` |
| M7-T03 | Demo MCP stdio tools + idempotent seed script | done | `mcp/demo_server.py` v1.1.0, `scripts/seed_agent_demo.py`, `tests/unit/test_demo_tools.py` (6) |
| M7-T04 | Console `/agent` live trace page | done | `console/src/pages/AgentPage.tsx`, `AgentPage.test.tsx` (4), `console/e2e/agent.spec.ts` (3) |
| M7-T05 | Live verification + docs | done | `reports/m7-agent-demo.md`, `reports/local/live_demo/m7/` (ignored), screenshots, docs updates |

M7 gate: met for a demo layer (2026-12-25); not released / not production-ready. Limits: no
token streaming, no multi-turn threads, no LLM approval resume, no hard model-call budget
enforcement.
