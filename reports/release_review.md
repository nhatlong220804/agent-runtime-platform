# release_review

| Field | Value |
|---|---|
| Milestone | M6 |
| Status | `complete` (M6-T09..T13: rollback drill, threat/design review, README/demo script, demo recording, release notes/tag `v0.1.0`) |
| Question | Threat review, rollback drill, known limitations, release notes evidence |
| Design | [docs/design/006-production-delivery.md](../docs/design/006-production-delivery.md); [docs/milestones/M6-production-delivery.md](../docs/milestones/M6-production-delivery.md) |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro, Docker Desktop 4.103.0 / Engine 29.10.2 / Compose v5.8.1, Python 3.12.10; previous candidate tag `v0.1.0-rc.1` (`c2fea81`) and current candidate `v0.1.0-rc.2` (T09 working tree) |
| Reproduce | Build previous images from tag `v0.1.0-rc.1`; build current with `APP_TAG=v0.1.0-rc.2 docker compose up -d --build`; follow [docs/RUNBOOK.md](../docs/RUNBOOK.md) §9-10 (raw transcript `reports/local/m6_t09_rollback.log`, git-ignored) |
| Raw data | `reports/local/m6_t09_rollback.log` (git-ignored) |

## 1. Rollback drill (M6-T09, complete)

Local pre-release tags used for the drill (not pushed; pushing a `v*` tag runs the release
workflow and the first real release is `v0.1.0` at M6-T13):

- Previous: annotated git tag `v0.1.0-rc.1` at `c2fea81` (M6-T07 state; app image does not
  contain the M6-T08 `agent_platform.workspace.verify` CLI).
- Candidate: `v0.1.0-rc.2` images built from the M6-T09 tree, compose tag `APP_TAG=v0.1.0-rc.2`.

| Step | Timestamp (UTC) | Observed |
|---|---|---|
| Candidate build/start | ready before 11:32:48Z; duration **45.83 s** | `APP_TAG=v0.1.0-rc.2 docker compose up -d --build`; all six long-running services healthy in **45.83 s**; `migrate` Exited (0), `workspace-init` Exited (0); `/health/ready` 200 `{database: ok, queue: ok}`; app image ID `sha256:2e358526a56608711b9e1f7c4217eb085a1280fc3431aa7d2d3dad2e082e6723`, console `sha256:cd5232bbf011207b5da4d61546cd75942cefa23cf8727c9338faa0953c7a776c`; `workspace.verify` importable |
| Baseline smoke + before state | 11:32:48Z - 11:32:49Z | `scripts/smoke.py`: run `155ae839-d0e4-460f-aa41-68e8038256ce` created/succeeded attempt 1 at 11:32:48.461-11:32:48.524Z, events `created, queued, started, succeeded`; DB counts `runs=1, run_events=4, alembic_version=1`, last run id `155ae839-d0e4-460f-aa41-68e8038256ce` recorded 11:32:49.238Z |
| Rollback first attempt | ~11:32:50Z - 11:35:00Z (129.77 s wait) | `.\task.ps1 rollback -Tag v0.1.0-rc.1` switched `api`/`worker`/`diff-worker` to `agent-platform:v0.1.0-rc.1`; `console` entered restart loop exit 127: `/docker-entrypoint.d/40-console-config.sh: not found`. Root cause: fresh `git worktree` checkout on Windows (`core.autocrlf=true`) gave the shell script CRLF; not a product-code regression (BUG-025). History counts stayed `1,4` unchanged |
| Rollback after fix | ~11:35:42Z - 11:35:50Z (7.91 s) | Rebuilt console `v0.1.0-rc.1` from LF-normalized checkout; retried `.\task.ps1 rollback -Tag v0.1.0-rc.1`: all four long-running app/console services healthy in **7.91 s** (recorded 11:35:50.153Z); `/health/ready` 200; console `/healthz` 200; images `agent-platform:v0.1.0-rc.1` (app ID `sha256:490b18ab22cd...`) and `agent-platform-console:v0.1.0-rc.1` (`sha256:7faba4b8eff8...`); DB counts still `runs=1, run_events=4, alembic_version=1` with the same last run id; `workspace.verify` **absent** on rc.1 (proves the previous image is live) |
| Smoke on rolled-back version | 11:35:50Z | `scripts/smoke.py` on rc.1: run `9f91465f-082e-4482-b55a-94723c92d19d` created/succeeded attempt 1 at 11:35:50.293-11:35:50.358Z, events `created, queued, started, succeeded`; history now `runs=2, run_events=8, alembic_version=1`, last run id `9f91465f-082e-4482-b55a-94723c92d19d` |
| Redeploy candidate | ~11:35:57Z - 11:36:12Z (15.27 s) | `.\task.ps1 rollback -Tag v0.1.0-rc.2`: all healthy in **15.27 s** (recorded 11:36:12.597Z); `/health/ready` 200; console proxy `/api/health/live` 200; images back at `agent-platform:v0.1.0-rc.2` and console `v0.1.0-rc.2`; history unchanged (`runs=2, run_events=8`, same last run id); `workspace.verify` present again. Live version at end of drill: **v0.1.0-rc.2** |
| Schema safety | 11:32-11:36Z | No migration exists between `c2fea81` and the T09 tree; `alembic_version` row count `1` and history counts unchanged across both switches; no downgrade was run or needed. Forward-recovery note: current migrations are forward-only, downgrade only when release notes say safe |

Additional evidence:

- `.gitattributes` now pins `*.sh text eol=lf` (BUG-025) and
  `tests/unit/test_compose_config.py` asserts both it and the `APP_TAG` image names; the compose
  stack and task targets were exercised locally as above.
- `make rollback TAG=<tag>` was added mirroring `.\task.ps1 rollback -Tag <tag>`; `make` is not
  installed on this Windows host, so the Makefile target was not invoked locally (same
  `APP_TAG=$(TAG) docker compose up -d --no-build` command line as the exercised task target).
- Two compose/rollback unit tests added (5 tests in `test_compose_config.py`); full local suite
  verified separately for M6-T09.

## 2. Threat review (M6-T10, complete)

`docs/THREAT_MODEL.md` was reviewed row by row against the implementation and committed
reports (not only the design). Result: **28/28 rows final** — 24 `mitigated (test)` (23 rows)
or `mitigated (design)` (TH-28) and 4 `accepted (reason)`:

| Threat | Decision | Reason / compensating note | Evidence |
|---|---|---|---|
| TH-10 | accepted | worker process holds the only Docker socket; never mounted into the sandbox container (privileged boundary) | [sandbox_security.md](sandbox_security.md), ADR 003 |
| TH-11 | accepted | single-tenant scope; content-addressed store is passive (no authorization by hash/path) | [sandbox_security.md](sandbox_security.md), design 001/002 |
| TH-24 | accepted | prompt is built from fixture/question text only; no host secret values enter sandbox/prompt | [sandbox_security.md](sandbox_security.md), `test_sandbox_isolation.py` |
| TH-26 | accepted | base images digest-pinned/tested and npm lock-filed, but Python deps use bounded ranges (no hash lock), no CVE scan or SBOM | [image_audit.md](image_audit.md), `test_image_audit.py`, `console/package-lock.json` |

- Every mitigated row names a test/report citation (policy adversarial matrix, sandbox
  security/Docker inspect tests, manifest/blob/verify tests, scheduler/webhook/reaper/zombie
  tests, redaction/bundle/history scans, compose/k8s config tests, rollback drill).
- Review covered sandbox controls, Docker socket handling, secret flow, output handling,
  console trust, supply chain and rollback against the code/tests; accepted risks are also
  listed in README limitations.
- Added `tests/unit/test_threat_model_doc.py` (2 tests): asserts TH-01..TH-28 all have allowed
  final statuses, evidence paths, accepted reasons, and that ADRs/designs are accepted with
  filled Spec-vs-reality sections.
- No formal penetration test or certification was performed (accepted risk; recorded).

## 3. Design review, ADRs and Spec vs reality (M6-T10, complete)

- Design docs 001–006 reviewed and marked accepted/implemented for their milestones;
  design 006 §10 Spec vs reality filled with the M6 deltas (compose `EchoRunner` gap, warm-base
  clean-start timing, `workspace-init` added after T01, `APP_TAG` local images vs pinned
  third-party bases, kind-only/k3s untested, dev-grade K8s dependencies, nightly informational
  gates, rollback/runbook findings, accepted security residuals).
- ADRs 001–010 accepted. ADR 001 gained its Spec-vs-reality table; ADR 010 moved from
  `proposed` to `accepted (M6-T10)` with consequences, revisit trigger and Spec vs reality.
- Consequences/revisit triggers remain recorded in each ADR; no ADR was superseded in M6.

## 4. Known limitations, release notes and demo (M6-T11..T13)

### Demo (M6-T12, complete)

- Artifact: [`docs/demo/demo.mp4`](../docs/demo/demo.mp4) (87.6 s, 1280x720, H.264/AAC, ~2.4 MB), poster
  [`docs/demo/poster.png`](../docs/demo/poster.png), linked from README `## Demo`; script/transcript
  [`DEMO_SCRIPT.md`](../docs/DEMO_SCRIPT.md).
- Content captured live on 2026-12-24 on this host: compose up/build (51.5 s incl. rebuild,
  all six long-running services healthy, migrate/workspace-init exit 0), ready 200, smoke run
  `ae74a6d6-19dd-454f-a22b-d5b3c9489384` succeeded attempt 1 with four ordered events;
  PostgreSQL outage readiness 503 `database=error` in 3.99 s, live 200, recovered in 0.26 s;
  `scripts/audit_sample.py` four audit rows (schema-invalid `deny` before provider call,
  `require_approval`, approved decision) and adversarial policy matrix 19 passed in 1.17 s;
  committed real version-diff report (150/150 compared, 44 `outcome_changed`, 0 new/fixed
  failures, 1 single-sample latency flag, 150 unknown cost/tokens NULL).
- Narration: one design decision (PostgreSQL-authoritative state, guarded/fenced transitions) and
  one honest failure (workspace benchmark speedup target missed; unreproduced 60 s queue delay
  recorded).
- Format: terminal-style walkthrough rendered from live captured output with synthesized
  voice-over and captions, **not** a raw desktop screen recording; the version-diff scene uses
  the committed report fallback.

### Known limitations, release notes and tag `v0.1.0` (M6-T11/M6-T13, complete)

README limitations and accepted risks are complete (M6-T11 rewrite + M6-T10 review).
`reports/final_verification.md` records the final matrix and known gaps. Release notes are
assembled by `.github/workflows/release.yml` from `reports/final_verification.md`, this report
and CHANGELOG, state **"Not production-ready"**, and attach tagged image tarballs
(`agent-platform-v0.1.0.tar.gz`, `agent-platform-console-v0.1.0.tar.gz`) + `SHA256SUMS`.
Tag `v0.1.0` (`fd79f2df`, commit `999e6e9`) was pushed at M6-T13; release workflow run
**`51583902850` succeeded** and published [`v0.1.0`](https://github.com/nhatlong220804/agent-runtime-platform/releases/tag/v0.1.0)
(2026-12-24T12:22:43Z) with `agent-platform-v0.1.0.tar.gz` (80,224,377 B),
`agent-platform-console-v0.1.0.tar.gz` (21,115,760 B), `SHA256SUMS` (208 B) and 28,595-char
notes (Not production-ready + verification matrix + known gaps). Re-downloaded tarballs
SHA-256 matched `SHA256SUMS` (`9c8a67e9…` app / `358b5548…` console). Dry-run evidence is in
`reports/heavy_ci.md` (run `51563984567`).

## 5. Measured

- Rollback from candidate `v0.1.0-rc.2` to previous `v0.1.0-rc.1` ready in **7.91 s** with
  history unchanged (`runs=1, run_events=4`, same last run id); smoke on previous version
  succeeded (2 runs / 8 events); redeploy to candidate ready in **15.27 s** with history still
  unchanged.
- Rollback does **not** delete run/audit history; previous image was observably distinct
  (`workspace.verify` absent vs present).
- First rollback attempt exposed Windows checkout CRLF bug in the console image (fixed with
  `.gitattributes`, BUG-025).
- Threat review: TH-01..TH-28 all have final statuses/evidence (24 mitigated, 4 accepted);
  design/ADR review complete (ADR 010 accepted); 2 doc-validation tests added.
- Demo recorded at M6-T12: 87.6 s narrated MP4 + poster linked from README; live captured
  outputs (run, DB outage, policy denial) plus committed diff report fallback.
- Release `v0.1.0` published at 2026-12-24T12:22:43Z (run `51583902850` success); release
  assets and `SHA256SUMS` verified by downloading both tarballs and comparing SHA-256 values.

## 6. Worse than expected / anomalies

- Fresh Windows worktree build of the previous tag produced a console image whose shell
  entrypoint had CRLF line endings (`not found`, exit 127), requiring a rebuild after LF
  normalization and adding `.gitattributes`; a clean Linux checkout would not hit this.
- Initial `make rollback` / `APP_TAG` support was missing from compose and task runners; added
  in M6-T09 and exercised via `task.ps1`.
- Accepted security/deployment residuals remain (single-host non-HA compose, dev-grade kind
  PostgreSQL/Redis with example Secret, no API token authentication / single trusted caller,
  single tenant, at-least-once effects, Python dependency ranges without hash lock/CVE scan/SBOM,
  no penetration test). These are explicitly accepted, not mitigated claims.
- The demo video is rendered from live captured terminal output with synthesized voice-over
  (not a raw desktop screen recording), and its version-diff scene uses the committed report
  fallback rather than replaying the RAG worker live.

## 7. Decision

- Accept M6-T09 rollback drill, M6-T10 threat/design review, M6-T11 README/demo script,
  M6-T12 demo recording and M6-T13 final verification/cleanup/tag `v0.1.0`. Release `v0.1.0`
  as **not production-ready** with the accepted risks and unmeasured gaps listed above and in
  `reports/final_verification.md`.

## 8. Next

1. Post-release: monitor nightly evidence, revisit accepted risks (API auth/multi-tenant, Python
   lock/CVE/SBOM, base-digest updates, HA/k3s) and re-check SLO unmeasured gaps after real use.

## 9. Gate checklist (from milestone doc)

- [x] clean-start instructions reproducible; all evidence linked (M6-T01/T08; `clean_start.md`, `final_verification.md` §1)
- [x] runbook commands exercised (T08); rollback/drain actually exercised (T08/T09)
- [x] README lists limitations and does not imply unsupported scale/accuracy/deployment (M6-T11)
- [x] demo shows one real run, failure/recovery, policy denial, version diff (M6-T12)
