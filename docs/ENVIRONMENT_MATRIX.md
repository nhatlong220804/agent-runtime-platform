# Environment Matrix

Where each kind of check is actually verified. A check is only "passing" in a column that has
the dependency and a recorded log. Anything not yet run is **unverified** until it appears in a
report.

## Environments

| Env | What it is | Has PostgreSQL | Has Redis | Has Docker | Has kind | Notes |
|---|---|---|---|---|---|---|
| `local` | Windows dev machine (Python 3.12) | no (planned: via compose/CI) | no | **no at M1 start** (CONSTRAINTS.md) | no | unit/API tests use in-memory adapters + SQLite; no Docker-dependent claim from here |
| `ci` | GitHub Actions `ubuntu-latest` | yes (service containers) | yes (service containers) | docker available for image build | no | PR gates G1-G5; nightly G6 |
| `compose` | Docker Compose on dev machine or CI runner | yes (container) | yes (container) | yes | no | smoke, manual demo, M2 benchmark on controlled host when a daemon exists |
| `kind` | kind / k3s single-node cluster | in-cluster StatefulSet (dev-grade) | same | yes | yes | M6 manifests verification |

> Local Docker was **not available** on the dev machine when M1 began. That fact must not be
> silently changed: if M2-T01 shows Docker is now present, record the version and date in
> `reports/m2-environment.md` before claiming local verification.

## What is verified where (current state, 2026-12-17)

| Check | local | ci | compose | kind | Evidence | Verified? |
|---|---|---|---|---|---|---|
| Lint / type / unit / API tests | yes (80 tests, ruff clean) | yes (G1 `lint-test`) | - | - | `reports/m1-verification.md`, CI run 50032044745 | yes |
| PostgreSQL + Redis integration | no | yes (12 tests) | smoke | - | CI `integration` job (run 50032044745) | yes |
| Compose clean start + smoke | no (Docker absent) | yes (`compose-smoke` job) | ran on CI runner | - | `reports/m1-verification.md`, CI run 50032044745 | yes (CI runner only; `reports/clean_start.md` still M6) |
| Snapshot benchmark (20k-50k files) | planned (needs Docker) | not a gate (G6 artifact) | planned | — | `reports/snapshot_benchmark.md` | no |
| Load 30-50 concurrent runs | planned (needs stack) | G6 nightly | planned | — | `reports/load_test.md` | no |
| Chaos worker kill / Redis restart | planned | G6 nightly | planned | — | `reports/chaos.md` | no |
| 100k event query | planned | planned (G5 or script) | planned | — | `reports/event_query.md` | no |
| Policy adversarial matrix | planned | planned (G5) | planned | — | `reports/policy_adversarial.md` | no |
| Console Playwright e2e | planned | planned (G3/G6) | planned | — | `reports/console_e2e.md` | no |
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

## Reproduce commands (fill when the code exists)

```text
local:    .\task.ps1 test ; .\task.ps1 lint
ci:       see .github/workflows/ci.yml (G1-G5 + G6 dispatch)
compose:  docker compose up -d --build ; docker compose run --rm smoke
kind:     kubectl apply -k deploy/k8s ; kubectl -n agent-platform get pods
```

## Known environment caveats

1. Windows path length / line endings for the workspace store: benchmark fixtures use short
   paths and ASCII + selected Unicode names; recorded in `reports/snapshot_benchmark.md`.
2. Docker Desktop / WSL2 memory limits must be recorded for M2 benchmark rows; they change the
   memory limit experiment.
3. A test that needs a service and skips when it is absent is reported as `unverified`, not
   `pass` (OBSERVABILITY_AND_EVIDENCE.md).
