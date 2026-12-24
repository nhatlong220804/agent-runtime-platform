# ADR 010 — Compose first, kind for delivery, split CI gates

| Field | Value |
|---|---|
| Status | accepted (M6-T10, 2026-12-24) — compose/kind/CI gates and rollback implemented and verified; k3s and cold-pull timing untested; see Spec vs reality |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/006-production-delivery.md |

## Context

M6 must make the platform reproducible, operable and reviewable, with a clean-start path an
outsider can follow, a release tag, CI gates that are meaningful (not flaky), and a deployment
target that can be shown on a dev machine. The previous milestones assume a local Docker daemon
for the sandbox and PostgreSQL/Redis compose services.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Docker Compose (chosen for dev + delivery target) | simple, inspectable, works on one machine | not HA; single host | chosen |
| kind / k3s manifests (chosen for M6 cluster proof) | shows Kubernetes fundamentals, probes, resource limits | heavier cluster setup; dev-machine resources | chosen as M6 deliverable, not the default dev loop |
| Helm chart | templating for multi-env | another tool for one app; reviewer needs Helm knowledge | rejected; raw manifests are more reviewable |
| Managed cloud services (EKS/RDS/ElastiCache) | realistic production shape | cost, credentials, not reproducible offline | out of scope; stated as not done |
| One giant CI job running everything on each PR | simple | slow feedback; load/chaos noise on shared runners; cost | rejected |
| Split fast PR gates + nightly/dispatch heavy harnesses (chosen) | fast review feedback; stable heavy evidence | needs workflow_dispatch/nightly wiring | chosen |
| Absolute public-runner performance thresholds as a gate | automatic | public runners are noisy; flakes | rejected; compare same-run baseline or informational trend |

## Decision

- **Dev & delivery target:** Docker Compose runs `postgres`, `redis`, `api`, `worker`
  (scheduler/reaper roles by env), `console`, plus a one-shot `migrate` job. One image, different
  commands per role; multi-stage, non-root, healthchecks, pinned base digests. An optional
  Prometheus profile exists only for dashboard evidence.
- **Kubernetes proof:** raw manifests for kind/k3s in `deploy/k8s/` (namespace, deployments,
  services, configmaps, example secrets, StatefulSets for dev-grade Postgres/Redis, migration
  Job, probes, resource requests/limits, `kubectl apply -k`). The report records which cluster
  was actually used.
- **CI gates:** G1 lint/type/unit+API; G2 PostgreSQL+Redis integration; G3 frontend
  typecheck/lint/test/build; G4 image build + compose smoke; G5 fast deterministic regression
  checks; G6 nightly/dispatch heavy benchmarks, load, chaos and Playwright; G7 tag release.
  Heavy gates never block PR feedback; PR gates never claim load/benchmark numbers.
- **Benchmark regression gate:** compares against a controlled same-run baseline; a public-runner
  absolute speed threshold is not a gate. Nightly results are artifacts plus a markdown summary.
- **Rollback:** tagged images plus previous-tag redeploy; migrations have downgrade or explicit
  forward recovery notes; the rollback procedure is exercised once and recorded.

## Consequences

- Positive: a reviewer can run the stack with one command; kind manifests show probes/limits
  without a Helm dependency; PR gates stay fast.
- Negative (accepted trade-off): compose is a single-host, non-HA deployment and must be
  described as such; k8s manifests run dev-grade Postgres/Redis, not production databases.
- Negative: nightly/dispatch jobs are not a merge gate; regressions are caught the next day
  unless manually noticed (documented as a known limitation).
- Harder later: multi-env (staging/prod) would justify Helm or a GitOps tool; not needed for one
  app.

## Revisit trigger

Reopen if a second environment or multi-tenant deployment appears, if a real managed database is
available, or if nightly regressions are missed without a merge gate (then add a cheaper
deterministic benchmark gate on PR).

## Spec vs reality

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| Compose stack (postgres, redis, api, worker, diff-worker, console, one-shot migrate) with healthchecks, optional Prometheus profile and clean start <= 10 min | Implemented; clean start 45.3 s no-cache with warm base images (compose smoke uses EchoRunner, sandbox only integration); M6-T08 added one-shot `workspace-init` and M6-T09 added `APP_TAG` image tags/rollback target | Added `workspace-init`, `APP_TAG` + rollback task/Makefile after runbook/rollback exercise; clean-start timing not re-run after `workspace-init` (sub-second) | 010 |
| Raw K8s manifests applied with kubectl/kustomize; probes, limits, migration Job | Implemented and applied on kind v0.31.0 single-node K8s v1.35.0 (30.6 s steady, 0 restarts; M6-T08 fsGroup fix re-applied 51.9 s); k3s not tested; DB/Redis dev-grade with example Secret | Added `fsGroup: 10001` for workspace PVC write; recorded kind-only/untested k3s limitation | 010 |
| Split fast PR gates G1-G5 from heavy nightly/dispatch G6/G7; no absolute public-runner performance thresholds | Implemented: read-only permissions, concurrency cancel-in-progress, timeouts, Linux skip guard, explicit G5 fast-regression; nightly/dispatch runs green with artifacts/summary; tag release dry-run green; heavy runs informational, not PR gates | Added console `npm run build` before nightly e2e and AOF-aware chaos expectation; release creation deliberately deferred to `v0.1.0` tag at M6-T13 | 010 |
| Tagged images + previous-tag rollback; migration downgrade or forward-recovery note | Drill executed: rc.2→rc.1 ready 7.91 s, history unchanged; no migration between tags so no downgrade needed; rollback exposed Windows CRLF checkout bug (fixed `.gitattributes`) | Added `.gitattributes`, `APP_TAG` compose tags, rollback targets; recorded drill in `reports/release_review.md` §1 | 010 |
| Compose is single-host non-HA; kind manifests are dev-grade, not production templates | True and accepted: no HA, no managed DB, static API token/no API auth, single-tenant, at-least-once effects, no pen test; documented in README limitations/risk review | Kept as accepted limitations; no production-readiness claim | 010 |
