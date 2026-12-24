# Environment Matrix

Where each kind of check is actually verified. A check is only "passing" in a column that has
the dependency and a recorded log. Anything not yet run is **unverified** until it appears in a
report.

## Environments

| Env | What it is | Has PostgreSQL | Has Redis | Has Docker | Has kind | Notes |
|---|---|---|---|---|---|---|
| `local` | Windows dev machine (Windows 11 Pro, Python 3.12.10) | via compose containers (not host-published) | via compose containers | Docker Desktop 4.103.0 / Engine 29.10.2 / Compose v5.8.1 (WSL2) installed 2026-12-17 (`reports/m2-environment.md`) | no | unit/API tests use in-memory adapters; Docker sandbox integration tests run locally; compose smoke verified locally and on CI |
| `ci` | GitHub Actions `ubuntu-latest` | yes (service containers) | yes (service containers) | docker available for image build | no | PR gates G1-G5; nightly G6 |
| `compose` | Docker Compose on dev machine or CI runner | yes (container) | yes (container) | yes | no | smoke, manual demo, M2 benchmark on controlled host when a daemon exists |
| `kind` | kind v0.31.0 single-node cluster (Kubernetes v1.35.0) on Docker Desktop | in-cluster StatefulSet (dev-grade) | same | yes | yes | M6 manifests verification; k3s untested |

> Local Docker was **not available** on the dev machine when M1 began. That fact must not be
> silently changed: if M2-T01 shows Docker is now present, record the version and date in
> `reports/m2-environment.md` before claiming local verification.

## What is verified where (current state, 2026-12-17)

| Check | local | ci | compose | kind | Evidence | Verified? |
|---|---|---|---|---|---|---|
| Lint / type / unit / API tests | yes (80 tests, ruff clean) | yes (G1 `lint-test`) | - | - | `reports/m1-verification.md`, CI run 50032044745 | yes |
| PostgreSQL + Redis integration | no | yes (12 tests) | smoke | - | CI `integration` job (run 50032044745) | yes |
| Compose clean start + smoke | yes (local Docker Desktop, `reports/m1-verification.md` §1a) | yes (`compose-smoke` job) | ran on CI runner and locally | - | `reports/m1-verification.md`, `reports/clean_start.md`, CI | yes (timed no-cache clean start 45.3 s, M6-T01) |
| K8s manifests apply + smoke | - | not a gate | - | yes (kind v0.31.0, K8s v1.35.0; 0 restarts, migrate 1/1, smoke ok) | `reports/k8s_apply.md` | yes (M6-T03/T04; k3s untested) |
| Snapshot benchmark (20k-50k files) | planned (needs Docker) | not a gate (G6 artifact) | planned | — | `reports/snapshot_benchmark.md` | no |
| Load 30-50 concurrent runs | planned (needs stack) | G6 nightly | planned | — | `reports/load_test.md` | no |
| Chaos worker kill / Redis restart | planned | G6 nightly | planned | — | `reports/chaos.md` | no |
| 100k event query | planned | planned (G5 or script) | planned | — | `reports/event_query.md` | no |
| Policy adversarial matrix | planned | planned (G5) | planned | — | `reports/policy_adversarial.md` | no |
| Console Playwright e2e + static service | yes (45 Vitest, 22 Playwright, bundle scan, local compose smoke `console smoke: ok`) | yes (`lint-test`: lint/typecheck/Vitest/build+bundle scan/Chromium e2e; `compose-smoke` includes console) | yes (`console` service `8088:8080`, smoke checks healthz/config/asset/proxy/forbidden patterns) | - | `reports/console_e2e.md` | yes (M5-T13) |
| K8s apply + smoke + migration job | no | no | no | planned | `reports/final_verification.md` | no |
| Rollback drill | planned | — | planned | planned | `reports/release_review.md` | no |

## Hardware and benchmark policy

- Benchmarks (snapshot, load, chaos) run on **one controlled machine**; its CPU, RAM, disk,
  filesystem, OS and container limits are written into the report header. Numbers from a
  different machine are never mixed.
- CI runner numbers are used for *relative* comparisons against a same-run baseline, never as
  absolute speed claims.
- Cache state (cold vs warm) is recorded for every benchmark row.
- Virtualised CI load tests are reported as CI numbers and labeled as such.

## Reproduce commands

```text
local unit/API:   .\task.ps1 lint ; .\task.ps1 test
local sandbox:    pytest -m integration tests/integration/test_sandbox_runner.py tests/integration/test_sandbox_isolation.py tests/integration/test_sandbox_signals.py
ci:               see .github/workflows/ci.yml (lint-test, integration, compose-smoke)
compose:          docker compose up -d --build ; python scripts/smoke.py
kind (M6):        kubectl apply -k deploy/k8s ; kubectl -n agent-platform get pods
```

## Known environment caveats

1. Windows path length / line endings for the workspace store: benchmark fixtures use short
   paths and ASCII + selected Unicode names; recorded in `reports/snapshot_benchmark.md`.
2. Docker Desktop / WSL2 memory limits must be recorded for M2 benchmark rows; they change the
   memory limit experiment.
3. A test that needs a service and skips when it is absent is reported as `unverified`, not
   `pass` (OBSERVABILITY_AND_EVIDENCE.md).
