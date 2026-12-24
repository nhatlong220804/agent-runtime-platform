# 006 - Reproducible Delivery, Operations and Release Evidence

| Field | Value |
|---|---|
| Author | Nguyen Hong Nhat Long |
| Date | 2026-12-17 |
| Status | complete (M6-T13) - M6-T01..T13 done: compose, image audit, K8s apply, G1-G5 PR gates, G6/G7 workflows, SLO filled, runbook exercised, rollback drill, threat/design review, README/demo, narrated demo MP4, final verification matrix, cleanup, tag `v0.1.0` + release notes (13/13; gate 10/10) |
| Milestone | [M6](../milestones/M6-production-delivery.md) |
| Related ADRs | [010-deployment-and-ci](../adr/010-deployment-and-ci.md) |
| Measured results | `reports/clean_start.md` complete (M6-T01): no-cache rebuild 25.7 s + start 18.7 s to all six services healthy + smoke 0.8 s = 45.3 s (<=10 min; base images warm), cached start 23.1 s + 0.8 s; optional Prometheus profile target up; compose smoke uses EchoRunner (limitation). `reports/image_audit.md` supporting complete (M6-T02): app image multi-stage `USER 10001:10001` (11 layers, ~353 MB), console `USER 101:101` (13 layers, ~74.6 MB), digest-pinned bases in Dockerfiles + compose, `docker history` 0 secret hits. M6-T03/T04 `deploy/k8s/` Kustomize manifests + kind v0.31.0 single-node K8s v1.35.0 apply: 30.6 s to steady state, 0 restarts, migrate Job 1/1, PVCs Bound, smoke exit 0 + console proxy 200 (`reports/k8s_apply.md` supporting; k3s untested). M6-T05 finalizes G1-G5 PR gates in `ci.yml`: read-only permissions, concurrency cancel-in-progress, job timeouts 20/25/20/10 min, JUnit skip guard rejecting skipped unit tests on Linux, explicit G5 `fast-regression` job (snapshot/policy/diff subset, local 103 passed 1 Windows skip ~3.6 s; `reports/ci_gates.md` supporting). M6-T06 G6 nightly/dispatch run `51566753118` success (benchmark 6/6 combos all restores verified, load 30/50 0 errors, chaos all pass incl. AOF Redis jobs preserved, Playwright 22 pass, artifacts + markdown summary; ~25.5 min total) and G7 release workflow dry-run `51563984567` built tagged images + `SHA256SUMS` + notes without creating a release (first tag release deferred to M6-T13) (`reports/heavy_ci.md` supporting). M6-T07 fills `docs/SLO.md` S-01..S-10 from reports (S-03 `POST /runs` p95 469.31/695.40 ms missed target kept visible; S-08 real-provider spend, production availability/telemetry/queue age explicitly unmeasured; 2 doc-validation tests). M6-T08 exercises `docs/RUNBOOK.md`: sections 1-8/11-14 verified (health, smoke, Prometheus target, backlog restart 2.75 s, DB/Redis outage recovery, pg_dump/restore 0.25/0.51 s counts match, workspace backup/restore verify ok, kind re-apply 51.9 s 0 restarts uid 10001 write); fixed missing `agent_platform.cli` commands, added `agent_platform.workspace.verify` CLI + 2 unit tests, compose `workspace-init` + K8s `fsGroup: 10001` workspace volume permissions, corrected API-token overclaim (BUG-023/024; `reports/runbook_exercise.md` supporting); M6-T09 drills rollback (`reports/release_review.md` §1 in progress: rc.2→rc.1 ready 7.91 s, history `1,4,last id,alembic=1` unchanged, rc.1 smoke ok (`2,8`), rc.2 redeploy 15.27 s history unchanged; `APP_TAG` compose tags, task/Makefile rollback, `.gitattributes` LF BUG-025; 2 new tests = 652 non-integration, 647 passed, 5 skipped). `final_verification.md` and `release_review.md` complete at M6-T13 (15/15 gate reports; final local 654 non-integration/86 integration/45 Vitest/22 Playwright green; cleanup audit clean; tag `v0.1.0` release notes generated) |
| Final verification + release (M6-T13) | `reports/final_verification.md` complete: 15/15 gate reports, 654 non-integration (649 passed, 5 Windows skips), 86 integration, 45 Vitest + 22 Playwright, compose/kind/rollback/demo audited; cleanup audit no forbidden tracked files/secrets, only intentional 2.4 MB demo MP4; tag `v0.1.0` pushed; release workflow run `51583902850` success published tagged app/console tarballs (80,224,377 / 21,115,760 B) + `SHA256SUMS` (downloads hash-verified) + 28,595-char not-production-ready release notes with known gaps |
| Demo (M6-T12) | `docs/demo/demo.mp4` (87.6 s, 1280x720 H.264/AAC, 2.4 MB) + poster linked from README: live captured smoke run, DB outage/recovery, policy-denial audit sample + policy matrix 19 passed, committed diff report fallback; synthesized narration + captions; honestly labelled rendered walkthrough (not raw screen recording) |
| Docs (M6-T11) | README rewritten for a 30-second read (not-production-ready status, evidence table with report links, architecture/quickstart/API, accepted risks, demo placeholder); `docs/DEMO_SCRIPT.md` 60-90 s script; docs links checked 0 missing; no code/test changes (654 non-integration) |
| Review (M6-T10) | `docs/THREAT_MODEL.md` reviewed: 28/28 threats final - 24 mitigated (test/design), 4 accepted with reasons (TH-10 worker-only Docker socket, TH-11 single-tenant/passive store, TH-24 prompt from fixtures/no secrets, TH-26 supply-chain residuals); all designs/ADRs accepted incl. ADR 010 with Spec vs reality filled; `reports/release_review.md` §2-3; 2 doc tests; no formal penetration test (accepted risk) |

## 1. Problem and why now

After M1-M5 the platform has a durable control plane, a sandboxed runner with a fast workspace
store, triggers, recovery, observability, a governed MCP tool path, version diff and a console.
What is still missing is the thing that turns a pile of scripts on one laptop into something
another engineer can run: **a reproducible deployment, a release process, an operational
runbook, a measured SLO and a rollback path that was actually exercised.**

M6 is the evidence that this repository can survive a code review and a hand-off to another
team: weekly-release readiness through a reproducible clean start, tested deployment artifacts,
an exercised runbook and a drilled rollback. It does **not** claim to be a large-scale
production service; it claims to be demonstrably operable and honest.

## 2. Goals / non-goals

- Goal: deterministic clean setup for API, worker, scheduler/reaper, PostgreSQL 16, Redis 7,
  sandbox runner, workspace store and console — from a clean checkout on a documented OS.
- Goal: non-root multi-stage images, pinned/configurable versions, healthchecks, migrations on
  start/job, secrets handling, explicit local vs production-like configuration.
- Goal: Docker Compose deployment plus kind/k3s manifests with probes, resource requests/limits,
  migration job and console service; no new managed service without a demonstrated need.
- Goal: SLO draft whose targets reference measured M1-M5 numbers (no aspirational numbers left
  unlabeled), alert candidates, bounded failure response.
- Goal: operational runbook covering start, health, backlog, stuck runs, recovery, snapshot
  corruption, policy failures, database/Redis outage and rollback — commands safe and actually
  exercised.
- Goal: full security/design review: every threat mitigated, tested or explicitly accepted.
- Goal: complete evidence set: every report in `reports/README.md` has a status; all ADRs have
  consequences and revisit triggers; all designs have `Spec vs reality`; demo video 60-90 s;
  release notes; tag `v0.1.0`.
- Non-goal: claiming high availability, a managed production service, enterprise security
  certification, sustained internet-scale load, or hiding limitations behind the phrase
  `production-ready`.
- Non-goal: building a new feature to fill time after M5; optional items are cut first.

## 3. Constraints (hard numbers)

| Constraint | Value | Source |
|---|---|---|
| Clean-start target | another person follows README from a clean checkout in <= 10 min | ROADMAP target |
| SLO inputs | measured M3 loads: p95, recovery time, queue age, error rate | reports/load_test.md, chaos.md |
| Compose services | postgres, redis, api, worker (scheduler+reaper role), console; optional prometheus profile | this design |
| kind/k3s | single-node cluster; in-cluster postgres/redis as dev-grade single replica; migration Job | this design |
| Image posture | non-root user, read-only rootfs where supported, healthcheck, pinned digests in compose | SECURITY_BASELINE.md |
| Release process | every release is a git tag + `reports/release_review.md` + verification matrix | ../../CONTRIBUTING.md |
| CI | GitHub Actions; heavy benchmarks nightly/dispatch, not on every PR | ADR 010 |
| Rollback drill | executed at least once and recorded with commands and observed state | this design |
| Demo | 60-90 s video/GIF showing one real run, one failure/recovery, one policy denial, one version diff | ROADMAP target |

## 4. Options considered

| Option | How it works | Why rejected / chosen | Evidence |
|---|---|---|---|
| Scripts + manual `docker run` commands | a `deploy.sh` with running containers | not reproducible, order-of-start traps, no health semantics | rejected |
| Docker Compose for M6 and local (chosen) | one file, healthchecks, migrations job/entrypoint, named volumes | simple, inspectable, matches local dev | ADR 010 |
| Helm chart | templated k8s release | overkill for one app; raw manifests are reviewable without Helm knowledge | rejected for M6; revisit if multiple environments multiply |
| Managed cloud (EKS, RDS, ElastiCache) | cloud services | cost and credentials out of scope; cannot be reproduced by reviewer offline | rejected; documented as "not done" |
| GitHub Actions only on PR | one job | long integration jobs slow feedback; benchmark noise on shared runners | rejected: split fast PR gates vs nightly/dispatch heavy |
| Benchmark regression gate with absolute public-runner thresholds | fail if p95 > 200 ms on any runner | public runners are noisy, gate would flake | rejected; ADR 010 uses same-run baseline or informational trend, gated only when stable |
| Tag `v0.1.0` after all reports + checklist (chosen) | release notes + verification matrix | honest v0.1.0, not a marketing `v1` | chosen |

## 5. Design

### 5.1 Components / deployment topology

```
                     ┌───────────────────────────── Docker Compose or kind (single node) ─────────────────────────────┐
  browser ──HTTPS──► │ console (nginx, static React bundle)                                                             │
                     │        │ /api (reverse proxy or configured API base URL)                                             │
                     │        ▼                                                                                          │
                     │ api (FastAPI + uvicorn, non-root)  ───────► postgres 16 (volume)                                  │
                     │        │  ▲                                                                                       │
                     │        ▼  │ RQ (orm: redis 7)                                                                    │
                     │ worker (claim, heartbeat, reaper, scheduler role flags) ──► docker daemon (host socket, worker     │
                     │        │                                                     only — never mounted into sandbox)   │
                     │        └─► workspace store volume (content-addressed blobs + manifests)                           │
                     │                  └─► sandbox container per run (Docker, no network, non-root, limits)             │
                     │ optional profile: prometheus scraping /metrics (for dashboard evidence)                           │
                     └──────────────────────────────────────────────────────────────────────────────────────────────────┘
```

Services and commands (one image, different command per role):

| Service | Command | Depends on | Healthcheck |
|---|---|---|---|
| `api` | `uvicorn agent_platform.api:app --host 0.0.0.0 --port 8000` | postgres healthy, redis healthy | `/health/live`, `/health/ready` |
| `worker` | `python -m agent_platform.worker` (scheduler/reaper enabled by env) | postgres, redis, docker socket, store volume | heartbeat metric / PID check via `worker heartbeat` file + log |
| `console` | nginx serving `/usr/share/nginx/html` built bundle | api healthy | HTTP 200 on `/` |
| `postgres` | official image 16 at pinned digest | — | `pg_isready` |
| `redis` | official image 7 at pinned digest | — | `redis-cli ping` |
| `migrate` | one-shot `alembic upgrade head` job/entrypoint dependency | postgres healthy | exit 0 (used as `depends_on` condition) |
| `prometheus` (profile optional) | scrape api/worker `/metrics` | — | — |

### 5.2 Interfaces / commands

```text
make up            # docker compose up -d --build (or: .\task.ps1 up)
make down          # docker compose down
make logs          # docker compose logs -f api worker
make test          # unit + API tests (no services)
make test-integration  # requires compose postgres/redis or CI services
make smoke         # health checks + one successful API run through a real worker
make k8s-apply     # kubectl apply -k deploy/k8s (kind/k3s context)
make rollback TAG=0.1.0-prev   # documented image retag + compose up -d / kubectl set image
```

Environment (`CONSTRAINTS.md` + this milestone):

| Variable | Default | Used by | Notes |
|---|---|---|---|
| `DATABASE_URL` | compose service URL | api, worker, migrate | never logged with password |
| `REDIS_URL` | `redis://redis:6379/0` | api, worker | queue only |
| `RUNNER` | `echo` in tests, `sandbox` in compose | worker | switch back to `echo` for rollback |
| `WORKSPACE_STORE` | `/data/workspace` | worker | volume mount |
| `SCHEDULER_ENABLED`, `REAPER_ENABLED` | `true` in compose | worker | flags logged once |
| `TOOL_GATEWAY_ENABLED`, `CONSOLE_ENABLED`, `DIFF_WORKER_ENABLED` | per compose | api/worker | |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | empty | api, worker | console exporter fallback |
| `WEBHOOK_SECRETS` | example only in `.env.example` | api | values never committed |
| `API_TOKEN` | generated in compose example | api, console config | console sends header; not baked in bundle |

### 5.3 Data / state safety

- **Volumes:** `pgdata`, `redisdata`, `workspace` (blobs/manifests). Backups are copy of the
  workspace directory plus `pg_dump`; documented in runbook with restore steps and a tested
  restore into a scratch volume.
- **Migrations:** Alembic; every migration has downgrade or an explicit "forward recovery only"
  note. A migration that cannot roll back is called out in the release notes with the forward
  recovery commands.
- **Rollback drill:** tag images with semver; rolling back means pinning the previous image tag
  for api/worker/console, `docker compose up -d`, verifying `/health/ready`, and confirming that
  existing run history and audit rows are unchanged (a query before/after). Worker drain:
  `docker compose stop worker` waits for grace, then forced kill; active runs are recovered by
  the M3 reaper on the next start.
- **Secrets:** `.env` ignored; `.env.example` names only; Docker secrets or file mounts are the
  documented production-like path; no secret in images, logs, audit or console bundle.

### 5.4 Failure modes / operations table

| Incident | Detection | Response | Runbook section |
|---|---|---|---|
| api crashes/restarts | container healthcheck, `/health/live` | restart policy, compose/k8s restarts; readiness gates traffic | Startup & health |
| queue backlog | alert candidate `oldest_queued_age_seconds` rising, worker down | check worker health, redis, restart worker, reconcile queue | Queue backlog |
| stuck / many `running` runs after crash | lease expiry metric, `run.recovered` events | verify reaper enabled; manual run of recovery command if needed | Stuck runs |
| snapshot store corruption | restore fails closed hash check; `snapshot_corruption` counter | identify affected manifest, quarantine, restore from backup, re-run affected runs | Snapshot corruption |
| policy failures / gateway down | `policy_unavailable` denials, gateway health | fail closed by design; fix service, re-run tool call; no bypass | Policy failures |
| DB outage | `/health/ready` false, API 503 | restart db, verify readiness, reconcile | Database outage |
| Redis outage | queue errors, `/health/ready` degraded | restart redis; reconciliation re-enqueues durable queued runs; no history lost | Redis outage |
| bad release | smoke or SLO breach after deploy | rollback procedure with previous tag, verify, announce in release notes | Rollback |
| secret rotation | scheduled | update env/secret, restart, verify no old value in logs | Secrets |

### 5.5 SLO draft (starter values measured in M3; updated in M6)

Table lives in [`../SLO.md`](../SLO.md); M6 accepts it only after every target has a measured
value from `reports/` or an explicit `unmeasured` label.

### 5.6 CI gates

| Gate | Trigger | Job | Pass condition |
|---|---|---|---|
| G1 | every PR/push | lint + type + unit/API tests | green, no skipped tests counted as pass |
| G2 | every PR/push | integration (postgres:16, redis:7 services) | all integration tests green |
| G3 | every PR/push | frontend typecheck/lint/test/build | green |
| G4 | every PR/push | compose smoke | clean build, health ready, one API-created run succeeds through real worker |
| G5 | every PR/push | fast deterministic regression checks (snapshot correctness small fixture, policy matrix, diff rules) | green within fixed time budget |
| G6 | nightly / workflow_dispatch | full benchmark (20k-50k files), load test, chaos, e2e Playwright | completed; results uploaded as artifacts; regressions compared against same-run baseline or reviewed manually |
| G7 | tag `v*` | release workflow | builds tagged images, creates GitHub release with verification matrix from reports |

## 6. Rollout and rollback

Rollout order for the release candidate: merge M6 PR → tag `v0.1.0` → CI release workflow builds
images → run clean-start on a second machine/account (or documented fresh directory) → publish
release notes with known limitations → demo recording.

Rollback of the release: previous tag's images redeployed; migration downgrade only if the
release notes say it is safe, otherwise forward recovery commands. The rollback drill is part of
the acceptance gate and is recorded with timestamps and observed state.

## 7. How we will know it works

| Check | Definition | Threshold | Report |
|---|---|---|---|
| Clean start | fresh clone in fresh environment → `compose up` → healthy + one smoke run | <= 10 min, zero undocumented manual steps | `clean_start.md` |
| Verification matrix | every row maps to a command or report | 100% rows have status + link | `final_verification.md` |
| Rollback drill | executed with timestamps, state before/after | history intact, readiness true within target | `release_review.md` |
| SLO | each target has measured value or `unmeasured` label | no unlabeled aspirational number | `SLO.md` + `release_review.md` |
| Threat review | each threat mitigated/tested/accepted | 100% | `docs/THREAT_MODEL.md` + `release_review.md` |
| K8s manifests | kind apply, pods ready, one smoke run, migration job succeeded | all probes green | `final_verification.md` |
| Demo | 60-90 s video | shows real run, failure/recovery, policy denial, version diff; narrates 1 decision + 1 failure | link in README |
| Reports index | every report exists or is marked `in progress`/`not started` with reason | no silent gaps | `reports/README.md` |

## 8. Risks

| Risk | Likelihood | Impact | Mitigation | Early signal |
|---|---|---|---|---|
| M6 becomes "write more docs" without a real deliverable | medium | weak final milestone | code deliverables: compose, k8s, CI, rollback drill; docs are evidence, not the product | PR has only markdown |
| kind/k3s resource limits on dev machine | medium | cannot run M6 manifests | single-node kind, low requests, postgres/redis small; fallback: k3s or document unverified | `kind create cluster` fails |
| Rolling all 6 milestones in limited time | high | incomplete evidence | cut optional items first (per ROADMAP), never cut tests/docs/measurements; status honestly says what is not done | a report says "in progress" at release |
| CI minutes / flaky e2e | medium | red gates | path filters, cached deps, retries only for infra; deterministic fixture data | e2e passes on rerun without code change |
| Claiming production readiness | medium | credibility of the release | README limitations section; `not production-ready` wording in release notes; SLO says measured only | README uses "production-ready" |
| Chinese whispers between design docs and behaviour | medium | reviewer finds mismatch | Spec vs reality filled in every design; release review cross-checks | design says X, tests assert Y |

## 9. Open questions

- [ ] Is the K8s target `kind` only, or also `k3s`? Decide by what runs on the dev machine at M6
  start; record which was executed.
- [ ] Should Prometheus run in compose default profile or optional profile? Default optional to
  keep clean-start light; screenshots use the profile.
- [ ] How long is the demo video, and what exactly does it show? Script in M6 milestone doc.
- [ ] Which reports remain `in progress` at v0.1.0 if time runs out, and where is that stated?
  Default: `reports/README.md` and release notes; never silently omitted.

## 10. Spec vs reality

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| Compose stack with healthchecks, one-shot migrate, optional Prometheus profile, named volumes; clean start <= 10 min | Implemented: 45.3 s no-cache with warm base images + smoke; compose smoke uses inert `EchoRunner` (sandbox runner verified by integration tests, not wired into compose); M6-T08 added `workspace-init`, M6-T09 `APP_TAG` tags | Added `workspace-init` and `APP_TAG` after runbook/rollback exercises; clean-start not re-timed after sub-second `workspace-init`; sandbox-in-compose left as gap | 010 |
| Images multi-stage, non-root, digest-pinned, secret-free | Implemented: app `10001:10001`, console `101:101`, base images pinned; locally built app/console tags use `APP_TAG` (not digest-pinned, rebuilt from source); `docker history` 0 secret hits | Updated image test to require digests for third-party compose images/bases; supply-chain residuals (Python ranges/no lock hashes/CVE scan/SBOM) accepted in TH-26 | 010 |
| K8s manifests applied with probes, limits and migration Job; kind/k3s proof | Implemented on kind v0.31.0 single-node K8s v1.35.0: 30.6 s steady, 0 restarts, migrate 1/1; re-applied after fsGroup fix 51.9 s; k3s untested; dev-grade Postgres/Redis with example Secret | Added `fsGroup: 10001` for workspace PVC write; documented kind-only/dev-grade limitations | 010 |
| G1-G5 fast PR gates; G6 nightly/dispatch heavy evidence; G7 tag release; no absolute public-runner perf thresholds | Implemented: PR gates + nightly/dispatch runs green with artifacts/summary; release workflow dry-run green; tag release creation deferred to `v0.1.0`; nightly is informational, not a merge gate | Fixed nightly console build and AOF-aware chaos expectation; recorded informational-gate limitation | 010 |
| Runbook commands written and exercised; rollback drill with previous tag, readiness and unchanged history | Implemented: sections 1-14 verified across T08/T09; rollback rc.2→rc.1 ready 7.91 s, history unchanged, rc.1 smoke ok, rc.2 redeployed 15.27 s; Windows CRLF checkout bug found and fixed | Added `workspace.verify`, `workspace-init`/fsGroup, `APP_TAG`/rollback targets, `.gitattributes`; recorded one unreproduced 60 s queue delay; backup/restore tested on small/empty data | 010 |
| Threat review every TH-01..TH-28 with status+evidence; all designs/ADRs accepted; known limitations | Implemented: 28/28 threats final (24 mitigated, 4 accepted with reasons); designs 001-006 + ADRs 001-010 accepted/reviewed; README limitations list accepted risks; no pen test, no HA, no production-ready claim | Added doc-validation tests; carried accepted residuals (single-tenant, static token/no API auth, dev-grade infra, Python supply chain) | 010 |
