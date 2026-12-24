# image_audit

| Field | Value |
|---|---|
| Report | `image_audit` (M6 supporting evidence, not one of the 15 gate reports) |
| Milestone | M6 |
| Status | `complete` |
| Date | 2026-12-24 |
| Commit | `5c4786c` (M6-T01) + M6-T02 working tree |
| Question | Are the application and console images multi-stage, non-root, digest-pinned, secret-free and lean? |
| Design | [design/006-production-delivery.md](../docs/design/006-production-delivery.md) §3, §5; [milestone M6](../docs/milestones/M6-production-delivery.md) M6-T02 |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro, Docker Desktop 4.103.0 / Engine 29.10.2, BuildKit; `python:3.12-slim`, `node:22-alpine`, `nginxinc/nginx-unprivileged:1.27-alpine` |
| Reproduce | `docker build -t agent-platform:audit . && docker build -t agent-platform-console:audit console`; then run the inspect/history commands in §1 |
| Raw data | `reports/local/m6_t02_build_app.log`, `reports/local/m6_t02_build_console.log` (git-ignored) |

## 1. Measured

### Dockerfiles and pinned base digests

| Image | Stages | Base image refs (pinned) | Final `USER` | Runtime contents |
|---|---|---|---|---|
| Application (`Dockerfile`) | 2 (`builder` -> `runtime`) | `python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016` (both stages) | `10001:10001` | virtualenv `/opt/venv` copied from builder + `alembic.ini`, `migrations/`, `scripts/`; no pip/build tools/source tree in final stage |
| Console (`console/Dockerfile`) | 2 (`build` -> final nginx) | `node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400`; `nginxinc/nginx-unprivileged:1.27-alpine@sha256:65e3e85dbaed8ba248841d9d58a899b6197106c23cb0ff1a132b7bfe0547e4c0` | `101:101` | static `dist/` + `nginx.conf` + runtime config entrypoint; no Node/npm in final stage |

Compose service images are also digest-pinned: `postgres:16-alpine@sha256:32d89e53...`,
`redis:7-alpine@sha256:7f7d30b7...`, `prom/prometheus:v2.55.1@sha256:2659f4c2...` (application,
worker, diff-worker, migrate and console are locally built from the Dockerfiles above).
M6-T09 changed the locally built compose images to `agent-platform:${APP_TAG:-dev}` and
`agent-platform-console:${APP_TAG:-dev}` so the same `APP_TAG` can pin a previous release for
rollback; third-party base images remain digest-pinned (`tests/unit/test_image_audit.py` checks
those plus Dockerfile bases).

### Build and image inspection results

| Check | Application image | Console image |
|---|---|---|
| Build command | `docker build -t agent-platform:audit .` | `docker build -t agent-platform-console:audit console` |
| Build wall time (warm BuildKit cache) | 32.1 s | 3.5 s |
| `docker image inspect --format '{{.Config.User}}'` | **`10001:10001`** | **`101:101`** |
| `docker run --rm --entrypoint id <img> -u` | **10001** | **101** |
| Layers in final image (`len .RootFS.Layers`) | 11 (base + 6 image layers) | 13 (base + 7 image layers) |
| Compressed-ish local size (`Size`) | 352,739,824 bytes (~353 MB; includes Python runtime + dependencies) | 74,579,862 bytes (~74.6 MB) |
| `docker history --no-trunc` secret-pattern hits | **0** across 21 entries | **0** across 34 entries |
| Scanned patterns | `password`, `passwd`, `secret`, `api_token`/`api-token`, `console_api_token`, `webhook_secrets`, `private_key`, `postgres(ql)://`, `redis://`, `agent:agent@`, PEM private key header | same |

### Secret/config handling

- No `ARG` or secret-like `ENV` is used in either Dockerfile; `.env` is excluded by both
  `.dockerignore` files (`tests/unit/test_image_audit.py` asserts this). Root `.dockerignore`
  also excludes `.git`, `.github`, `.venv`, tests, docs, reports, `console`, `deploy`,
  `node_modules`; console `.dockerignore` excludes `node_modules`, `dist`, `e2e`, test results
  and `*.md`.
- The console image contains no API token: it is generated at container start from
  `CONSOLE_API_TOKEN` (default empty) by `40-console-config.sh` (M5-T13); the built bundle scan
  is 0 findings.
- `docker history` contains only build commands (`pip install`, `npm ci`, `npm run build`,
  `COPY`, `chown`/`chmod`, `USER`), no credentials or connection strings.
- Runtime config for the application image comes from compose/k8s environment variables
  (`DATABASE_URL`, `REDIS_URL`, etc.); nothing is baked into the image.

### Runtime regression check after the Dockerfile rewrite

`docker compose up -d --build` with the pinned images: all six services became healthy
(postgres, redis, api `/health/ready`, console `/healthz`, worker and diff-worker RQ
registration checks); `scripts/smoke.py` exited 0 (`smoke: ok`, `console smoke: ok`).
Unit tests `tests/unit/test_image_audit.py` (4) assert multi-stage structure, digest pinning,
non-root final user, no build args/secret-like ENV/broad COPY, and dockerignore entries;
`tests/unit/test_compose_config.py` also requires compose health/capabilities and the
`APP_TAG` image naming; `tests/unit/test_image_audit.py` requires compose third-party images
(every `image:` except the two locally built `${APP_TAG}` names) to carry `@sha256:` digests
(M6-T09 adjustment).

## 2. Worse than expected

- **Image size is moderate, not tiny.** The application image is ~353 MB because the Python
  virtualenv includes all runtime dependencies (FastAPI, SQLAlchemy/psycopg, OpenTelemetry,
  MCP SDK, RQ, etc.) on `python:3.12-slim`; only build/pip caches are excluded. No multi-arch
  build, dependency slimming or distroless base was attempted in M6-T02.
- **Digests are pinned to the manifest-list digests observed locally on 2026-12-24.**
  Re-pulling/updating a base image requires updating the pin (and re-running this audit);
  no automated digest-update bot exists.
- **Only Dockerfile static checks are in CI unit tests.** The live `docker inspect`/`history`
  audit is a manual/local record in this report, not a CI gate; the base-image layers
  themselves (e.g. nginx base history contains its own `ARG UID`/`GID` entries) are not
  flattened or rebuilt.
- **No vulnerability/CVE scan, SBOM or image signing** was performed; the audit covers
  non-root user, layer/content minimality, digest pinning and secret absence only.
- **Docker healthchecks are not baked into the images.** Health is role-specific and lives in
  compose (`api` `/health/ready`, console `/healthz`, worker/diff-worker queue registration,
  migrate exit code) and will be defined per deployment in K8s manifests; putting an HTTP
  healthcheck in the shared application image would misreport the worker/migrate roles.

## 3. Decision

- Accept the M6-T02 image audit: both images are multi-stage, run as non-root (`10001:10001`
  and `101:101` verified via image config and `id -u`), use digest-pinned bases, carry no
  build args/secrets/config and have clean `docker history` scans.
- Keep the shared application image for api/worker/diff-worker/migrate with role commands and
  orchestration-level healthchecks; keep the console image separate.

## 4. Next

1. M6-T03/T04: K8s manifests using the digest-pinned images with probes/resources/security
   context (read-only root where supported) and a recorded kind apply.
2. M6-T10 threat review: add image supply-chain items (digest updates, CVE scanning, SBOM) as
   explicit accepted gaps if not implemented before release.
3. M6-T13 final verification matrix: link this report from `final_verification.md`/release notes.

## 5. Limitations

- Digest pins reflect local pulls on 2026-12-24; platform-specific consumption assumes
  linux/amd64 manifests (the multi-arch manifest-list digest is pinned).
- Local `Size` is uncompressed Docker image size, not registry transfer size.
- `docker history` scans build-command text; it cannot prove absence of a secret encoded in a
  file layer, though the Dockerfile/context rules exclude `.env` and no secret files are copied.
- No CVE scanner/SBOM/signing; no cold BuildKit cache timings recorded here (M6-T01 records a
  no-cache clean build).

## 6. Gate checklist (M6-T02)

- [x] image inspect asserts non-root — app `10001:10001` (`id -u` 10001), console `101:101`
      (`id -u` 101)
- [x] `docker history` has no secrets — 0 hits across 21 (app) and 34 (console) entries
- [x] multi-stage, minimal runtime layers — builder virtualenv copied into clean runtime;
      console build stage produces `dist/` served by nginx-unprivileged
- [x] pinned base digests - Dockerfiles and compose third-party service images carry `@sha256:` digests; locally built app/console use `APP_TAG` (M6-T09); asserted by unit tests
