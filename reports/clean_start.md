# clean_start

| Field | Value |
|---|---|
| Report | `clean_start` |
| Milestone | M6 |
| Status | `complete` |
| Date | 2026-12-24 |
| Commit | `c99b1e8` (M5 close) + M6-T01 working tree |
| Question | Can a newcomer go from fresh checkout to healthy + smoke run in <= 10 min? |
| Design | [design/006-production-delivery.md](../docs/design/006-production-delivery.md) §5, §7; [milestone M6](../docs/milestones/M6-production-delivery.md) |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro, Docker Desktop 4.103.0 / Engine 29.10.2 / Compose v5.8.1 (WSL2, cgroup v2), Python 3.12.10 host for `scripts/smoke.py`; run on 2026-12-24 from the repository checkout at `C:\Users\Subinn\Documents\Default Project\projects\04-agent-platform` |
| Reproduce | `docker compose down -v --remove-orphans --rmi local; docker compose build --no-cache; docker compose up -d; API_BASE_URL=http://localhost:8000 CONSOLE_BASE_URL=http://localhost:8088 python scripts/smoke.py` |
| Raw data | `reports/local/m6_t01_build_nocache.log`, `reports/local/m6_t01_up.log`, `reports/local/m6_t01_smoke.log` (git-ignored) |

## 1. Measured

### Timed clean start (warm base images, no Docker build cache)

Prerequisite: Docker Desktop running; repository checkout present. No manual database
migration, volume creation, console build or seed step was needed. Commands were exactly
those in the header.

| Phase | Command | Wall time | Observed result |
|---|---|---:|---|
| Stop old stack + remove project images/volumes | `docker compose down -v --remove-orphans --rmi local` | - | six project images and named volumes removed |
| Images (no layer cache) | `docker compose build --no-cache` | **25.7 s** | built `agent-platform-api`, `worker`, `migrate`, `diff-worker` (same Dockerfile) and `console`; pip/npm downloads performed fresh |
| Start stack | `docker compose up -d` | 18.7 s to all healthy | postgres healthy, migrate exit 0, api healthy (`/health/ready`), worker healthy, diff-worker healthy, redis healthy, console healthy |
| **Start-to-ready total** | down -> all services healthy + HTTP ready | **44.5 s** | all six health checks passed; migrate ExitCode 0 |
| Smoke run | `API_BASE_URL=http://localhost:8000 CONSOLE_BASE_URL=http://localhost:8088 python scripts/smoke.py` | **0.8 s** | exit 0: `smoke: ok` (full output in `m6_t01_smoke.log`) |
| **Total** | fresh build -> healthy -> smoke passed | **45.3 s** | target <= 10 min: **met** with large margin (base images already pulled) |

A second run with Docker's layer cache present was also measured: `docker compose up -d
--build` returned in 16.5 s and all services were healthy (including `worker` and
`diff-worker`) 23.1 s after the command started; smoke took 0.8 s. Timings on a cold machine
that must also pull base images (`postgres:16-alpine`, `redis:7-alpine`, `python:3.12-slim`,
`node:22-alpine`, `nginxinc/nginx-unprivileged:1.27-alpine`, and
`prom/prometheus:v2.55.1` only under the optional profile) were not measured; the 10-minute
target has ample headroom for pulls on a normal connection.

### Compose health output after clean start

`docker compose ps` after the no-cache start:

```text
SERVICE      STATUS
api          Up (healthy)   # healthcheck: GET /health/ready -> 200
console      Up (healthy)   # healthcheck: wget -qO- http://127.0.0.1:8080/healthz
diff-worker  Up (healthy)   # healthcheck: python -m agent_platform.worker.healthcheck (HEALTHCHECK_QUEUE=diffs)
worker       Up (healthy)   # healthcheck: python -m agent_platform.worker.healthcheck (HEALTHCHECK_QUEUE=runs)
postgres     Up (healthy)   # pg_isready -U agent -d agent_platform
redis        Up (healthy)   # redis-cli ping
```

`migrate` is a one-shot compose job (`alembic upgrade head`) that exited 0; `api`, `worker`,
`diff-worker` and `console` depend on `migrate: service_completed_successfully`, and all
long-running services declare `restart: unless-stopped`. The smoke run created run
`2ba32022-9cf2-42a7-90e7-3f002e668a23`, replayed it idempotently (HTTP 200, same id), waited
for the RQ worker to finish it (`status=succeeded`, `attempt=1`), verified ordered events
`run.created, run.queued, run.started, run.succeeded`, and checked the console shell,
runtime config, built asset, `/api/health/live` proxy and forbidden-pattern scan
(`console smoke: ok http://localhost:8088`).

### Final compose contents (M6-T01)

- Services: `postgres`, `redis`, `migrate`, `api`, `worker`, `diff-worker`, `console`, and an
  opt-in `prometheus` service under `profiles: ["prometheus"]` (not started by default).
- Named volumes: `pgdata` (`postgres` `/var/lib/postgresql/data`), `redisdata` (`redis`
  `/data`, with `redis-server --appendonly yes`), `workspace` (`worker` `/data/workspace`,
  `STORE_DIR=/data/workspace`), and `prometheusdata` (optional profile).
- Healthchecks: postgres, redis, api (`/health/ready`), console (`127.0.0.1:8080/healthz`,
  fixed from `localhost` after the IPv6-only resolution failure described below),
  worker (`runs` queue registration in Redis), diff-worker (`diffs` queue registration in
  Redis). `migrate` health is its exit code via compose dependency condition.
- Optional Prometheus profile was started separately with
  `docker compose --profile prometheus up -d prometheus`; `GET http://localhost:9090/api/v1/targets`
  reported `agent-platform-api http://api:8000/metrics health=up error=` (config in
  `deploy/prometheus/prometheus.yml`). It was then stopped with the stack.
- Worker healthcheck behavior was exercised: `docker compose stop worker` made the
  healthcheck `unhealthy` within 12 s (RQ registration removed on graceful stop), and
  `docker compose start worker` returned it to `healthy` within 12 s.

### Image and build facts

- Application image: `Dockerfile` (Python 3.12-slim, non-root uid/gid 10001) used by
  `api`, `worker`, `diff-worker` and the `migrate` job with different commands.
- Console image: `console/Dockerfile` (Node 22 build stage including bundle scan ->
  `nginxinc/nginx-unprivileged:1.27-alpine`, uid/gid 101).
- Base image tags used here: `postgres:16-alpine`, `redis:7-alpine`, `python:3.12-slim`,
  `node:22-alpine`, `nginxinc/nginx-unprivileged:1.27-alpine`, optional
  `prom/prometheus:v2.55.1`. Digest pinning and image-history audit are M6-T02, not this task.
- Python change: new `agent_platform.worker.healthcheck` module (worker registration check
  per RQ queue) with 3 unit tests; `tests/unit/test_compose_config.py` (3 tests) locks the
  compose services/job/healthchecks/profiles/volumes contract. `PyYAML` added to dev extras.

## 2. Worse than expected

- **The console healthcheck was initially broken on IPv6 hosts.** `wget http://localhost:8080/healthz`
  resolved `localhost` to `::1` inside the unprivileged nginx container, while nginx listens
  on IPv4 port 8080 only, so the console reported `unhealthy` with `Connection refused` even
  though host `http://localhost:8088/healthz` returned 200. Fixed the healthcheck to
  `http://127.0.0.1:8080/healthz` (BUG-022). The first clean-start attempt therefore took
  277 s and never reached all-healthy; only the rerun above is the recorded measurement.
- **Compose smoke still runs the inert `EchoRunner`.** The worker and diff-worker processes
  are real containers through PostgreSQL/Redis/RQ, but the smoke fixture's `agent_name=echo`
  input uses the echo workload, not a Docker-sandboxed agent run (sandbox execution needs a
  sibling container bind mount from the host and is verified by the Docker integration
  suites). Design 006's "RUNNER=sandbox in compose" is not true for this stack yet; this is
  recorded as a limitation for M6-T02/design-006 Spec vs reality rather than claimed.
- **Cold base-image pulls were not timed.** Base images were already present locally; the
  no-cache build did re-download Python and npm dependencies, but a brand-new machine also
  pulls ~hundreds of MB of base images. The 10-minute target is still expected to hold but
  that case is unmeasured.
- **Prometheus scrapes the API only.** The worker exposes no HTTP `/metrics` endpoint (M3
  design limitation: API-process scrape), so the optional profile does not scrape workers.

## 3. Decision

- Accept M6-T01 final compose: services, one-shot migrate job, healthchecks for all
  long-running services, opt-in Prometheus profile, and named volumes for PostgreSQL, Redis,
  workspace store and Prometheus data.
- Record 44.5 s start-to-ready and 45.3 s including smoke on this host (no-cache rebuild,
  warm base images) as the clean-start evidence; target <= 10 min met.
- Keep the echo workload in compose smoke and record the sandbox-runner difference honestly
  in design/ADR Spec vs reality; do not claim sandbox execution in compose.

## 4. Next

1. M6-T02 image audit: pin base image digests, verify non-root users/read-only rootfs where
   supported, inspect history for secrets/config, and decide whether sandbox runner can be
   enabled in a Linux compose profile.
2. M6-T03/T04 K8s manifests + recorded kind apply (and smoke run).
3. M6-T05/T06 CI gates G1-G5 finalization, G6 nightly/dispatch and G7 release workflow.

## 5. Limitations

- Timed on this Windows/Docker Desktop host with base images cached; cold-pull timing and
  other OS/CPU/Docker versions are not measured.
- The smoke run uses `EchoRunner` inside the real worker container; it does not exercise a
  sandbox container through compose.
- Optional Prometheus profile was smoke-checked for a healthy API scrape target, not for
  dashboards, long retention or alerting.
- `reports/local/` logs are git-ignored; this report records the extracted numbers.
- Base image digests were pinned after this T01 measurement in M6-T02 (see `image_audit.md`).
- **Post-T01 compose change (M6-T08):** one-shot `workspace-init` service was added to chown
  the `workspace` volume to uid 10001 after a runbook exercise found the non-root worker could
  not write it; the 45.3 s number was measured before that service existed and was not
  re-timed (it is sub-second; observed Exited 0 in the M6-T08 runbook exercise, see
  `runbook_exercise.md`).

## 6. Gate checklist

- [x] clean checkout instructions work without hidden manual steps — exact sequence above
      starts from checkout with no manual migration/seed/volume commands
- [x] health paths distinguish live/ready/degraded/down; smoke run passes — `/health/live`,
      `/health/ready`, console `/healthz`, worker/diff-worker Redis registrations, postgres/
      redis healthchecks; smoke exit 0 with ordered events and console check
- [x] fresh start <= 10 min target evaluated — **44.5 s** to all healthy + **0.8 s** smoke =
      **45.3 s** no-cache rebuild (base images warm); cached second run 23.1 s + 0.8 s
