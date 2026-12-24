# k8s_apply

| Field | Value |
|---|---|
| Report | `k8s_apply` (M6 supporting verification evidence, not one of the 15 gate reports) |
| Milestone | M6 |
| Status | `complete` |
| Date | 2026-12-24 |
| Commit | M6-T03/T04 working tree on top of `563156d` |
| Question | Do the raw K8s manifests apply on a single-node kind cluster with probes green, a successful migration Job and one smoke run? |
| Design | [design/006-production-delivery.md](../docs/design/006-production-delivery.md) §5, §7; [milestone M6](../docs/milestones/M6-production-delivery.md) M6-T03/T04 |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro, Docker Desktop 4.103.0 / Engine 29.10.2; `kind v0.31.0 go1.25.5 windows/amd64`; kind node image Kubernetes **v1.35.0** (Debian bookworm); `kubectl` client v1.36.1 |
| Reproduce | `kind create cluster --name agent-platform`; `docker build -t agent-platform:local .`; `docker build -t agent-platform-console:local console`; `kind load docker-image agent-platform:local agent-platform-console:local --name agent-platform`; `kubectl apply -k deploy/k8s`; `kubectl -n agent-platform get pods,jobs,svc,pvc`; port-forward `svc/api` 18000:8000 and `svc/console` 18088:8080 then `API_BASE_URL=http://127.0.0.1:18000 CONSOLE_BASE_URL=http://127.0.0.1:18088 python scripts/smoke.py` |
| Raw data | `reports/local/m6_t03_k8s.log` (git-ignored) |

## 1. Manifests (M6-T03)

`deploy/k8s/` (Kustomize, namespace `agent-platform`, `kubectl apply -k deploy/k8s` or
`make k8s-apply` / `.\task.ps1 k8s-apply`):

| Resource | Kind | Key settings |
|---|---|---|
| `agent-platform` | Namespace | all resources |
| `agent-platform-config` | ConfigMap | non-secret runtime env from compose (`STORE_DIR=/data/workspace`, scheduler/reaper/reconcile flags, JSON logs, OTel enabled, diff polling, console API base `/api`) |
| `agent-platform-secrets` | generated Secret (`secretGenerator` from `secret.env.example`) | development-only example values; no real Secret committed (checked by unit test) |
| `postgres` | StatefulSet + headless Service | `postgres:16-alpine@sha256:32d89e...`, volumeClaimTemplate `pgdata` 1Gi, `pg_isready` readiness/liveness, requests 100m/128Mi limits 500m/512Mi |
| `redis` | StatefulSet + headless Service | `redis:7-alpine@sha256:7f7d30...`, `--appendonly yes`, volumeClaimTemplate `redisdata` 512Mi, `redis-cli ping` probes, requests 50m/64Mi limits 250m/256Mi |
| `migrate` | Job (`backoffLimit=3`, `ttlSecondsAfterFinished=3600`) | initContainer waits for `postgres:5432`; main command `alembic upgrade head`; `restartPolicy: Never`; read-only rootfs + `/tmp` emptyDir |
| `api` | Deployment + ClusterIP Service `api:8000` | initContainer `wait-for-migration` (polls Alembic revision until head); uvicorn factory command; startup `/health/live`, readiness `/health/ready`, liveness `/health/live`; `USER 10001:10001`, read-only rootfs + `/tmp`; requests 100m/192Mi limits 500m/512Mi; rolling update maxUnavailable 0 |
| `worker` | Deployment + PVC `workspace` 1Gi | initContainer `wait-for-migration`; `python -m agent_platform.worker`; `HEALTHCHECK_QUEUE=runs`; readiness/liveness exec `python -m agent_platform.worker.healthcheck`; workspace PVC at `/data/workspace`; `strategy: Recreate`; `USER 10001:10001`, read-only rootfs + `/tmp`; requests 100m/192Mi limits 500m/512Mi |
| `diff-worker` | Deployment | initContainer `wait-for-migration`; `python -m agent_platform.diff.worker`; `DIFF_WORKER_ENABLED=true`, `HEALTHCHECK_QUEUE=diffs`; same probes/security/resources as worker; shares workspace PVC |
| `console` | Deployment + NodePort Service `console:8080` (30088) | image `agent-platform-console:local`; `/healthz` httpGet readiness/liveness on port 8080; `USER 101:101`, `allowPrivilegeEscalation: false`; `readOnlyRootFilesystem: false` (entrypoint writes `config.js`, nginx writes caches); requests 25m/32Mi limits 200m/128Mi |

All application/console pods set `runAsNonRoot`, `seccompProfile: RuntimeDefault` and drop
`ALL` capabilities. `tests/unit/test_k8s_manifests.py` (5 tests) asserts the kustomization
resources + example-only secret, workload probes/resources/security contexts, API/console/
worker probe contracts, migration Job shape, and StatefulSet storage/Service selectors.

## 2. kind apply and smoke (M6-T04; re-verified after M6-T08 fsGroup change)

> M6-T08 added `fsGroup: 10001` to worker/diff-worker pods after a workspace write check
> failed conceptually (root-owned PVC); re-applied on a fresh kind cluster: steady state
> **51.9 s**, 7 pods Running/Completed, 0 restarts, migrate 1/1, and `kubectl exec` into worker
> showed `id -u` 10001 wrote/read `/data/workspace/runbook_test.txt`; smoke was not re-run in
> this re-verification (T04 smoke below still stands on the same manifests apart from fsGroup).

Cluster used: **kind v0.31.0**, single-node cluster `agent-platform`, node
`agent-platform-control-plane` Kubernetes **v1.35.0**, CRI containerd with locally loaded
images (`agent-platform:local`, `agent-platform-console:local`; base images pulled from Docker
Hub). `kind create cluster --wait 120s` reached Ready in **17 s**.

| Step | Result |
|---|---|
| `docker build -t agent-platform:local .` (warm BuildKit cache) | 26.7 s |
| `docker build -t agent-platform-console:local console` | 1.4 s |
| `kind load docker-image agent-platform:local agent-platform-console:local --name agent-platform` | both images present on node |
| `kubectl apply -k deploy/k8s` (fresh namespace after delete) | 16 resources created |
| Time from apply to steady state (all 7 pods Ready/Completed, `migrate` `succeeded=1`) | **30.6 s** |
| Pod restarts at steady state | **0** for all containers (api, console, diff-worker, worker, postgres, redis, migrate) |
| `migrate` Job | `Complete 1/1`, `succeeded=1` |
| PVCs | `pgdata-postgres-0` 1Gi Bound, `redisdata-redis-0` 512Mi Bound, `workspace` 1Gi Bound (`standard` local-path) |
| `scripts/smoke.py` via `kubectl port-forward` (`api` 18000:8000, `console` 18088:8080) | exit **0**: `events ok: ['run.created', 'run.queued', 'run.started', 'run.succeeded']`, `console smoke: ok`, `smoke: ok` |
| Console same-origin proxy `GET http://127.0.0.1:18088/api/health/ready` | HTTP **200** (nginx proxies to `api:8000` in-cluster) |

Before adding the `wait-for-migration` initContainers, the first apply reached ready in 70 s
but worker/diff-worker restarted 2-3 times because they raced the migration Job; the
initContainers removed all restarts (the recorded 30.6 s run has 0 restarts). A single API
startup-probe refusal warning is expected while uvicorn binds port 8000.

## 3. Limitations

- Single-node kind on a Windows Docker Desktop host; **k3s was not tested**. No control-plane
  HA, no multi-node scheduling, no NetworkPolicies, no Ingress/TLS, no PodDisruptionBudgets.
- Postgres and Redis are single-replica StatefulSets with dev-grade credentials from the
  checked-in example Secret; storage is the kind `standard` local-path provisioner, not a
  durable production volume. Replace the Secret out-of-band for any shared cluster.
- No Prometheus manifest in K8s (compose optional profile only); metrics are scraped from
  `api:8000/metrics` if a Prometheus is added.
- Images are local `:local` tags loaded into kind; release tags/digests and image pulling from
  a registry are M6 release work. `imagePullPolicy: IfNotPresent`.
- Console pod is not read-only-rootfs (runtime `config.js`/nginx caches); worker still uses
  the inert default `EchoRunner` (no Docker socket/sandbox runner in K8s, recorded as a
  limitation in `clean_start.md`).
- `secret.env.example` is rendered by kustomize into a development Secret; it contains only
  throwaway demo credentials and is not a production secret.
- Timings are wall-clock on this machine with warm Docker layer caches and are not a
  performance guarantee.

## 4. Decision

- Accept M6-T03/T04: raw manifests in `deploy/k8s/` are the deployment contract; a kind
  single-node cluster applies them with green probes, successful migration Job, persistent
  volumes and a passing smoke run; k3s and multi-node remain untested and are declared as
  limitations.

## 5. Gate checklist (M6-T03/T04)

- [x] manifests include migration Job, probes and requests/limits (unit-tested)
- [x] `kubectl apply -k deploy/k8s` on kind succeeded; all pods Ready/Completed, 0 restarts
- [x] migration Job succeeded (`1/1`)
- [x] one smoke run through the in-cluster worker succeeded; console proxy `/api/` 200
- [x] commands + cluster version documented (`make k8s-apply`, RUNBOOK, this report)
