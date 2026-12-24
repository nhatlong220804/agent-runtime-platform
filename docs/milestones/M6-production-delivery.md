# M6 — Reproducible Delivery, Operations and Release Evidence

| Field | Value |
|---|---|
| Status | complete - M6-T01..T13 done (13/13 tasks); final verification matrix, cleanup, tag `v0.1.0` and release notes done; gate 10/10 passed; all 15 gate reports complete |
| Milestone | M6 of 6 |
| Objective | Make the platform reproducible, operable, reviewable and honest enough for another engineer to run |
| Dependencies | M1-M5 gates passed |
| Design | [006-production-delivery.md](../design/006-production-delivery.md) |
| ADR | [010-deployment-and-ci](../adr/010-deployment-and-ci.md) |
| Reports | `reports/clean_start.md` (complete, M6-T01); `reports/final_verification.md`, `reports/release_review.md` (complete, M6-T13); 15/15 gate reports complete |
| Documents | [`SLO.md`](../SLO.md), [runbook](../RUNBOOK.md), [threat model](../THREAT_MODEL.md), ADR/design updates |
| Effort | 4-7 focused sessions; release checklist gates the tag |

## 1. Why this slice

Production-quality delivery means tested code, reviewable decisions, useful documentation and a
release another team can consume. M6 proves weekly-release readiness rather than adding another
feature or claiming a local sample is production infrastructure. It does **not** claim to be a
large-scale production service; it claims to be demonstrably operable, reproducible and honest
about its limits.

## 2. Scope

**In scope**

- Deterministic clean setup for API, worker, scheduler/reaper, PostgreSQL 16, Redis 7, sandbox
  runner, workspace store and console.
- Non-root multi-stage images, healthchecks, pinned/configurable versions, migrations, secrets
  handling, explicit local vs production-like configuration.
- Docker Compose deployment and kind/k3s manifests with probes, resource requests/limits,
  migration job, console service; no new managed service without demonstrated need.
- SLO draft with measured starter values, alert candidates, bounded failure response, documented
  rollback/recovery path.
- Operational runbook: startup, health, queue backlog, stuck runs, recovery, snapshot corruption,
  policy failures, database/Redis outage, rollback.
- Full security/design review; every threat mitigated, tested or explicitly accepted.
- Complete reports, architecture diagram, design docs/ADRs, Spec vs reality, known limitations,
  demo video/GIF, release notes, `v0.1.0` candidate.

**Out of scope**

- Claiming high availability, a managed production service, enterprise security certification,
  sustained Internet-scale load, or hiding limitations behind `production-ready`.
- New features after M5.

## 3. Deliverables

| Deliverable | Path | Done when |
|---|---|---|
| Final compose stack | `docker-compose.yml` (+ migrate job) | clean start healthy <= 10 min; smoke run passes |
| K8s manifests | `deploy/k8s/` | apply to kind/k3s; pods ready; migration job succeeds; one smoke run |
| Multi-stage image | `Dockerfile` | non-root; pinned digests; healthcheck; read-only where supported |
| CI gates G1-G5 + G6 nightly/dispatch + G7 release | `.github/workflows/` | all gates green on PR; heavy jobs dispatchable |
| SLO | `docs/SLO.md` | every target has measured value or `unmeasured` label |
| Runbook | `docs/RUNBOOK.md` | every incident row has safe commands actually exercised |
| Threat model | `docs/THREAT_MODEL.md` | each threat mitigated/tested/accepted with evidence link |
| Demo | link in README | 60-90 s video: real run, failure/recovery, policy denial, version diff; 1 decision + 1 failure narrated |
| Release notes + tag | `CHANGELOG.md`, `v0.1.0` | verification matrix table; known gaps; rollback instructions; published 2026-12-24T12:22:43Z by release workflow run `51583902850` with tarballs + `SHA256SUMS` verified |
| Reports | `reports/clean_start.md`, `final_verification.md`, `release_review.md` | complete; `reports/README.md` index updated |

## 4. Task breakdown

| ID | Slice | Task | Done when |
|---|---|---|---|
| M6-T01 | S1 Compose | Final compose: services, migrate job, healthchecks, profiles (prometheus optional), named volumes | clean checkout + `compose up` → ready; one smoke run; <= 10 min recorded |
| M6-T02 | S1 Images | Multi-stage Dockerfile audit: non-root user, pinned base digests, no secrets/config baked, minimal layers | image inspect asserts non-root; `docker history` has no secrets |
| M6-T03 | S2 K8s | `deploy/k8s/` manifests: namespace, deployments (api/worker/console), services, configmaps, secret example, StatefulSets Postgres/Redis (dev-grade), migration Job, probes, resources | kind apply → pods ready; smoke run succeeds; report says which cluster |
| M6-T04 | S2 K8s | `kubectl`/Make targets documented; read-only root where supported; resource requests/limits match local measured capacity | commands in README verified |
| M6-T05 | S3 CI | Finalize G1-G5 PR gates (lint/type/unit, integration PG+Redis, frontend, compose smoke, fast regression checks) | each gate green on a real PR; total time reasonable |
| M6-T06 | S3 CI | G6 nightly/dispatch: full benchmark, load, chaos, Playwright artifacts; G7 release workflow: images + GitHub release | workflows run via dispatch; artifacts uploaded; release created from tag |
| M6-T07 | S4 SLO | Fill `docs/SLO.md` from measured M1-M5 numbers; alert candidates with rationale; unmeasured labels | no unlabeled aspirational numbers |
| M6-T08 | S4 Runbook | Write `docs/RUNBOOK.md` from the failure table; exercise start/health/backlog/recovery/rollback commands; record outputs | each section has verified command/output; rollback drill recorded |
| M6-T09 | S4 Rollback | Rollback drill: previous tag redeploy, readiness check, history unchanged query before/after | timestamped record in `release_review.md` |
| M6-T10 | S5 Review | Security/threat review `docs/THREAT_MODEL.md`: trust zones, threats, mitigations/tests/accepts; design review pass over designs/ADRs | every threat row has status + evidence link; ADRs accepted; Spec vs reality filled |
| M6-T11 | S5 Docs | Update README (limitations, architecture, quickstart, reports links, demo, "not production-ready" wording); CHANGELOG; reports index; demo script | README 30 second read; every number links to a report |
| M6-T12 | S6 Demo | Record 60-90 s demo: real run, failure/recovery, policy denial, version diff; narrate 1 design decision + 1 failure | video/GIF linked in README |
| M6-T13 | S6 Release | Final verification matrix; cleanup accidental files/secrets; tag `v0.1.0`; release notes with known gaps | final checklist all ticked or explicitly waived with reason |

## 5. Contracts and operations (summary)

```text
make up / down / logs / test / test-integration / smoke / k8s-apply / rollback TAG=
./task.ps1 up | down | test | smoke | k8s-apply | rollback
GET /health/live, /health/ready   -> ready distinguishes live, ready, degraded, down
```

Env vars: `DATABASE_URL`, `REDIS_URL`, `RUNNER` (`echo` for rollback, `sandbox` in compose),
`WORKSPACE_STORE`, `SCHEDULER_ENABLED`, `REAPER_ENABLED`, `TOOL_GATEWAY_ENABLED`,
`CONSOLE_ENABLED`, `DIFF_WORKER_ENABLED`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `API_TOKEN`,
`WEBHOOK_SECRETS` (example only). Secrets in `.env` ignored; `.env.example` names only.

Rollback: tag images with semver; rollback = pin previous image tags for api/worker/console,
`compose up -d`, verify `/health/ready`, confirm run/audit history unchanged; worker drain =
`compose stop worker` (grace) then forced kill; active runs recovered by reaper on next start.
Migrations have downgrade or explicit forward-recovery note in release notes.

## 6. Test matrix (final)

| Layer | Final checks |
|---|---|
| Clean start | fresh checkout → install → `compose up` → ready → one smoke run; time <= 10 min; no undocumented steps |
| Composite smoke | api health; worker heartbeat; scheduler creates a cron run; webhook signed delivery creates a run; approval blocks/resumes; diff job completes; console loads and shows states |
| CI gates | G1-G5 green on PR; G6 dispatch run with artifacts; G7 tag release |
| K8s | kind apply; migration job Complete; pods ready; one smoke run; probes reflect readiness |
| Rollback | drill recorded; history intact; readiness recovers within stated time |
| Threats | each `THREAT_MODEL.md` row mitigated/tested/accepted with link |
| Evidence | every report in `reports/README.md` is complete, `in progress`, or explicitly not done with reason |
| Docs ↔ reality | each design has Spec vs reality; each ADR has consequences + revisit trigger; README claims match reports |

## 7. Acceptance gate

- [x] clean checkout instructions work on the stated OS/environment without hidden manual steps;
- [x] all service and browser health paths distinguish live, ready, degraded and down;
- [x] real PostgreSQL/Redis, sandbox, MCP, diff, console, load and recovery evidence is linked;
- [x] every ADR includes alternatives, consequences and revisit triggers;
- [x] design documents include measured `Spec vs reality` and unresolved questions;
- [x] threat model explains sandbox/container privileges and output/secret handling;
- [x] runbook commands are safe and scoped; rollback/drain procedures were actually exercised;
- [x] README lists limitations and does not imply unsupported scale, accuracy or deployment;
- [x] demo shows one real run, a failure/recovery path, a policy denial and a version diff;
- [x] all six milestone reports summarise measured, worse-than-expected, decision and next.

## 8. Evidence to publish

Quickstart + clean-start log; deployment architecture; test/verification matrix; SLO/runbook;
rollback evidence; demo link; complete reports; a concise engineering write-up centred on
snapshot optimisation, crash recovery and MCP policy.

## 9. Review lens

| They will check | Passing looks like | What fails review |
|---|---|---|
| Clean start honesty | fresh env, timed, exact commands; failures documented | "works on my machine"; hidden manual step |
| Release discipline | tag + release notes + verification matrix; known gaps stated | v1.0.0 tag with "in progress" reports hidden |
| Rollback actually exercised | timestamped drill with before/after state | rollback steps written but never run |
| SLO sanity | targets derived from measured reports or labelled unmeasured | numbers copied from blog posts or unrelated projects |
| Threat model | every trust boundary, privilege, secret flow has status + evidence | "validated inputs" as a complete security story |
| Limitations | README names what is not production-safe | "production-ready" anywhere without evidence |
| CI design | fast PR gates separate from heavy nightly; no flaky absolute perf gates | everything in one slow job; public-runner p95 gate |
| Docs ↔ code | spec-vs-reality filled; ADR revisit triggers; reports index complete | design claims behaviour tests don't show |

**Design-review questions:** what stops a clean setup on a new machine today; which migration
could prevent rollback and how will you detect it; which alert indicates harm rather than mere
resource utilisation; what remains unsuitable for real production and why; which design decision
changed most after measurement.

## 10. Risks & mitigations

| Risk | Mitigation | Early signal |
|---|---|---|
| M6 becomes more docs without real deliverable | code deliverables: compose, k8s, CI, rollback drill; docs are evidence | PR has only markdown |
| kind/k3s resource limits | single-node kind, small requests; record which cluster ran | cluster create fails |
| Time shortage | cut optional items first; never cut tests/docs/measurements; status honestly says what is not done | report says "in progress" at release |
| CI minutes / e2e flakes | path filters, cached deps, retries only for infra; deterministic fixture data | e2e passes on rerun |
| "production-ready" language slips into README | limitations section; release notes say `not production-ready` | README uses "production-ready" |
| Design docs drift from behaviour | Spec vs reality in every design; release review cross-check | design says X, test asserts Y |

## 11. Design review questions

1. What stops a clean setup on a new machine today?
2. Which migration could prevent rollback and how will you detect it?
3. Which alert indicates harm rather than mere resource utilisation?
4. What remains unsuitable for real production and why?
5. Which design decision changed most after measurement?

## 12. Definition of Done for the release

- [x] `docker compose up` or K8s runs from a clean repo; demo runs a real agent through the platform.
- [x] Snapshot/restore benchmark + profile report with numbers.
- [x] Load + chaos reports with p95/recovery numbers.
- [x] MCP gateway + policy + audit + adversarial matrix.
- [x] Diff API + React/TS console + e2e.
- [x] Design doc + ADRs + runbook + SLO + Spec vs reality.
- [x] CI gates green, tag `v0.1.0`, demo video, README 30 seconds to understand.
