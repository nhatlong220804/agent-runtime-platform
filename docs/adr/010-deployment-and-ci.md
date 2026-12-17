# ADR 010 — Compose first, kind for delivery, split CI gates

| Field | Value |
|---|---|
| Status | proposed (accepted at M6 start; not implemented) |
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
| Docker Compose (chosen for dev + delivery target) | simple, inspectable, JD asks for Docker, works on one machine | not HA; single host | chosen |
| kind / k3s manifests (chosen for M6 cluster proof) | shows Kubernetes fundamentals, probes, resource limits; JD lists k8s | heavier cluster setup; dev-machine resources | chosen as M6 deliverable, not the default dev loop |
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

Not implemented yet. Fill after M6.
