# final_verification

| Field | Value |
|---|---|
| Milestone | M6 |
| Status | `complete` (2026-12-24) |
| Question | Does the complete verification matrix pass (incl. kind and rollback), and is `v0.1.0` safe to tag with known gaps? |
| Design | [M6 milestone](../docs/milestones/M6-production-delivery.md), [design 006](../docs/design/006-production-delivery.md) |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro host; Docker Desktop 4.103.0 / Engine 29.10.2 / Compose v5.8.1; kind v0.31.0 single-node Kubernetes v1.35.0; Python 3.12.10; Node 22 console; GitHub Actions `ubuntu-latest` |
| Reproduce | Commands below; final local pass on 2026-12-24; CI runs recorded on `main`; release workflow runs on tag `v0.1.0` |
| Evidence | [reports/README.md](README.md) (15/15 gate reports complete + 6 supporting reports) |

## 1. Verification matrix

Every row maps a requirement to a command that was run or a committed report with a direct link.

| Area | Requirement / check | Final result | Command / evidence |
|---|---|---|---|
| Unit + API (G1/G3) | Non-integration Python suite green | **654 collected: 649 passed, 5 skipped on Windows** (symlink/POSIX-mode checks; CI Linux runs them) on final local run | `pytest -m "not integration"`; [`m1-verification.md`](m1-verification.md), [`STATUS.md`](../docs/STATUS.md) |
| Lint | Ruff clean | All checks passed (`src tests scripts`) | `ruff check src tests scripts`; CI `lint-test` |
| Integration (G2) | Real PostgreSQL 16 + Redis 7 + Docker sandbox + MCP stdio | **86 passed** locally on final run (PostgreSQL 16/Redis 7 containers) | `pytest -m integration`; [`sandbox_security.md`](sandbox_security.md) |
| Console (G3) | ESLint, typecheck, Vitest, build, bundle scan, Playwright e2e | ESLint + `tsc --noEmit` clean; **45 Vitest**; build JS 309.53 kB / 93.67 kB gzip; bundle scan 0 secret/HTML findings; **22 Playwright passed** (incl. 10 accessibility axe/keyboard tests, 0 WCAG A/AA violations light/dark) | `npm --prefix console run lint/typecheck/test/build/e2e`; [`console_e2e.md`](console_e2e.md) |
| Compose clean start (G4) | Fresh checkout → stack healthy + smoke in <= 10 min | **45.3 s** no-cache rebuild with warm base images (25.7 s build + 18.7 s start + 0.8 s smoke); cached start 23.1 s; compose smoke uses inert `EchoRunner` (recorded gap); one-shot `workspace-init` added after T01 not re-timed (sub-second) | [`clean_start.md`](clean_start.md), [`runbook_exercise.md`](runbook_exercise.md) |
| Compose operations | Health, queue backlog, PG/Redis outages, workspace corruption, backup/restore | Runbook sections 1–8/11–14 exercised: ready 200, console 200 + proxy; backlog run `succeeded` attempt 1 after worker start; PG outage 503 at 3.97 s / live 200 / recovered 0.03 s; Redis 3.99 s / 0.02 s; pg_dump restore counts `3,12,1` match; workspace verify `ok entries=3 blobs=2 logical_bytes=9 unique_bytes=9`; fixed BUG-023/BUG-024 | [`runbook_exercise.md`](runbook_exercise.md), [`RUNBOOK.md`](../docs/RUNBOOK.md) |
| K8s (G5 / kind) | Apply manifests, migration Job, probes, smoke, console proxy | kind v0.31.0 single-node K8s v1.35.0: steady state **30.6 s**, 0 restarts, migrate 1/1, 3 PVCs Bound, smoke exit 0, console proxy 200; re-verified after `fsGroup: 10001` fix at **51.9 s**, 0 restarts, uid 10001 write to `/data/workspace`; **k3s explicitly waived** (not installed/tested; kind used for cluster proof) | [`k8s_apply.md`](k8s_apply.md), [`deploy/k8s/`](../deploy/k8s) |
| Images | Multi-stage, non-root, digest-pinned bases, secret-free | App `USER 10001:10001` (~353 MB), console `USER 101:101` (~74.6 MB), base digests pinned, `docker history` **0 secret hits** (21/34 entries), M6-T09 `APP_TAG` compose tags + `.gitattributes` LF fix | [`image_audit.md`](image_audit.md) |
| CI gates G1–G5 | 4 PR/push jobs green on main | `lint-test`, `integration`, `compose-smoke`, `fast-regression` all green (latest verified main run `51582288321`; read-only permissions, concurrency cancel, timeouts 20/25/20/10 min, Linux skip guard, G5 8-file deterministic subset) | [`.github/workflows/ci.yml`](../.github/workflows/ci.yml), [`ci_gates.md`](ci_gates.md) |
| Heavy gates G6/G7 | Nightly/dispatch artifacts; release workflow dry-run | Nightly run `51566753118` **success** (5/5 jobs ~25.5 min): benchmark 6/6 combos restores verified, load 30/50 0 errors, chaos all pass incl. AOF Redis, Playwright 22, 9 artifacts + summary; release dry-run `51563984567` success (tagged tarballs ~80.2/21.1 MB + `SHA256SUMS` + notes, no release); G6 informational, not a PR gate (recorded) | [`heavy_ci.md`](heavy_ci.md), [`.github/workflows/nightly.yml`](../.github/workflows/nightly.yml), [`release.yml`](../.github/workflows/release.yml) |
| Policy + adversarial (M4) | Gateway/registry/policy/approvals/budgets/audit | 18/18 adversarial matrix rows, fail-closed 1/1, policy p50 0.0162 / p95 0.0200 ms, per-`(run,tool)` rate limit, one-time approvals, sanitised audit; real `search_policy` injection stays data, no extra call | [`policy_adversarial.md`](policy_adversarial.md), [`m4-audit_sample.md`](m4-audit_sample.md) |
| Model cost (M4) | Budgets pre-check/post-accounting and unknown handling | 8 deterministic fake-provider scenarios; pricing `v1`; pre-check refusals 0 provider calls; post overruns cost 0.200000 + `overruns=1` + text withheld; unknown usage cost NULL never zero; real paid provider spend **unmeasured** | [`model_cost.md`](model_cost.md) |
| Load + SLO (M3/M6) | 30/50 concurrent load; SLO targets measured or explicit gaps | 0 errors; 30/30 + 50/50 succeeded; GET p95 13.6–26.2 ms met; POST p95 **469.31/695.40 ms missed** kept visible; S-01..S-10 all measured/unmeasured; production availability/telemetry/queue age and real-provider spend `unmeasured` | [`load_test.md`](load_test.md), [`SLO.md`](../docs/SLO.md) |
| Event query (M3) | 100k events query p95 | 5,000 runs / 100,000 events; six scenarios p95 6.9–11.6 ms (< 200 ms met); index plans verified | [`event_query.md`](event_query.md) |
| Chaos/recovery (M3/M6) | Worker kill, zombie, Redis crash, duplicate scheduler, DB outage, poison | Worker kill recovery 40.565 s, zombie 40.350 s (< 60 s); Redis lost 4 jobs → reconciled all once attempt 1 in 26.451 s (M6 AOF preserves jobs); duplicate scheduler one cron run; DB outage 0.444 s recovery; poison fails `lease_expired` attempt 2; one unreproduced 60 s queued delay recorded (limitation) | [`chaos.md`](chaos.md), [`heavy_ci.md`](heavy_ci.md) |
| Version diff (M5) | Real two-version RAG diff + exclusions/unknown rules | Diff `3628da47...`: 150/150 compared, 0 excluded, **44 `outcome_changed`** (answered 120→76), 0 new/fixed, 1 single-sample `latency_regression`, cost/tokens NULL with 150 unknown; ~48.6 s; N=1 limitation | [`version_diff.md`](version_diff.md) |
| Runbook | All commands safe, exercised, and accurate | Sections 1–14 verified across M6-T08/T09; corrected nonexistent CLI commands, volume permissions, API-token overclaim; backup/restore tested on small/empty local data | [`runbook_exercise.md`](runbook_exercise.md), [`release_review.md`](release_review.md) §1 |
| Rollback drill | Previous tag redeploy, readiness, history unchanged | candidate `v0.1.0-rc.2` → previous `v0.1.0-rc.1`: ready **7.91 s**, readiness/console 200, `runs=1, run_events=4, alembic=1` + last run id unchanged, rc.1 smoke ok (`2,8`), rc.2 redeploy **15.27 s** history unchanged; fixed BUG-025 CRLF; `make` target not run locally (same command as exercised task target) | [`release_review.md`](release_review.md) §1 |
| Threat + design review | All TH rows statused/linked; designs/ADRs accepted with Spec vs reality | **28/28** threats final: 24 mitigated (test/design), 4 accepted with reasons (TH-10/11/24/26); ADRs 001–010 accepted; designs 001–006 with Spec vs reality; 2 doc-validation tests | [`THREAT_MODEL.md`](../docs/THREAT_MODEL.md), [`release_review.md`](release_review.md) §2–3 |
| README + docs | 30-second read, limitations, architecture, quickstart, every number links to report | README rewritten M6-T11 (not-production-ready status, evidence table, architecture, quickstart, API, accepted risks, repository map); docs relative links **0 missing** across 81 files; docs tab/encoding checks clean | [`README.md`](../README.md), [`DEMO_SCRIPT.md`](../docs/DEMO_SCRIPT.md) |
| Demo | 60–90 s demo: real run, failure/recovery, policy denial, version diff; 1 decision + 1 failure | `docs/demo/demo.mp4` **87.6 s** 1280×720 H.264/AAC 2.4 MB + poster; live captured smoke run, PG outage/recovery, real policy-denial audit sample + 19 matrix tests, committed diff fallback; synthesized narration/captions; honestly labelled rendered walkthrough (not raw desktop capture) | [`demo.mp4`](../docs/demo/demo.mp4), [`release_review.md`](release_review.md) §4 |
| Cleanup / secrets | No accidental files or secrets; clean working tree | `git ls-files` audit: no `.env`, `reports/local/`, `.venv/`, `node_modules/`, `__pycache__/`, `console/dist/`; only file >2 MB is intentional `docs/demo/demo.mp4` (2.4 MB); tracked secret-pattern scan 0 hits; `reports/local/` git-ignored; `.env.example` names only; kind dev example Secret documented; `git status` clean after commit | cleanup audit (commands in §2) |
| Release | Tag `v0.1.0`, tagged images, checksums, release notes with known gaps | Tag `v0.1.0` (`fd79f2df`, commit `999e6e9`) pushed; release workflow run **`51583902850` success** built `agent-platform:v0.1.0` + `agent-platform-console:v0.1.0` tarballs (80,224,377 / 21,115,760 B) + `SHA256SUMS`, and published [`v0.1.0`](https://github.com/nhatlong220804/agent-runtime-platform/releases/tag/v0.1.0) at 2026-12-24T12:22:43Z with 28,595-char notes assembled from this report + `release_review.md` + CHANGELOG (**Not production-ready**, matrix + known gaps). Re-downloaded tarballs hash-matched `SHA256SUMS` (`9c8a67e9…` app / `358b5548…` console). Dry-run was run `51563984567` | [`.github/workflows/release.yml`](../.github/workflows/release.yml), [`heavy_ci.md`](heavy_ci.md), [`CHANGELOG.md`](../CHANGELOG.md) |

## 2. Cleanup audit (commands and results)

```powershell
git status --short                         # clean before commit; no untracked accidental files
git ls-files | Select-String -Pattern "^\.env$|^reports/local/|^\.venv/|node_modules/|^console/dist/|__pycache__"
# -> no forbidden tracked paths
git ls-files | ... length > 2 MB           # -> only docs/demo/demo.mp4 (2,400,649 bytes), intentional
git grep -nEI "(sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|-----BEGIN (RSA |OPENSSH )?PRIVATE KEY-----)"
# -> 0 matches (console/package-lock.json excluded)
git check-ignore -v reports/local/m6_t09_rollback.log
# -> .gitignore:20:reports/local/
```

`.env.example` contains variable names/examples only; `.env` and `reports/local/` are ignored.
The Kubernetes `secret.env.example` values are explicitly dev placeholder examples for kind
(accepted risk in THREAT_MODEL). No generated caches, virtualenv, node_modules, dist bundles
or personal documents are tracked.

## 3. Acceptance gate (M6 milestone §7) — all 10 items

- [x] clean checkout instructions work on the stated OS/environment without hidden manual steps
      (README Quickstart; `clean_start.md` 45.3 s; `make` absent on Windows noted with task.ps1 parity)
- [x] all service and browser health paths distinguish live, ready, degraded and down
      (`/health/live`, `/health/ready` 503 PG/Redis outage tests, console `/healthz`)
- [x] real PostgreSQL/Redis, sandbox, MCP, diff, console, load and recovery evidence is linked
- [x] every ADR includes alternatives, consequences and revisit triggers (ADR 001–010 accepted)
- [x] design documents include measured `Spec vs reality` and unresolved questions
      (designs 001–006; design 006 §10 filled at M6-T10)
- [x] threat model explains sandbox/container privileges and output/secret handling
      (TH-01..TH-28 statused with evidence; accepted risks in README limitations)
- [x] runbook commands are safe and scoped; rollback/drain procedures were actually exercised
- [x] README lists limitations and does not imply unsupported scale, accuracy or deployment
- [x] demo shows one real run, a failure/recovery path, a policy denial and a version diff
- [x] all six milestone reports summarise measured, worse-than-expected, decision and next;
      all 15 gate reports complete (`reports/README.md`)

**Definition of Done (§12):**

- [x] `docker compose up` and K8s run from a clean checkout; demo runs a real agent through the platform
- [x] Snapshot/restore benchmark + profile report with numbers (target not met, recorded honestly)
- [x] Load + chaos reports with p95/recovery numbers
- [x] MCP gateway + policy + audit + adversarial matrix
- [x] Diff API + React/TS console + e2e
- [x] Design docs + ADRs + runbook + SLO + Spec vs reality
- [x] CI gates green, tag `v0.1.0`, demo video, README 30-second read

## 4. Measured

- Local final pass: 654 non-integration (649 passed, 5 Windows skips), 86 integration, 45 Vitest,
  22 Playwright e2e, ESLint/typecheck/build/bundle scan clean, ruff clean.
- Compose clean start 45.3 s (warm bases); K8s kind apply 30.6 s / re-apply 51.9 s, 0 restarts;
  rollback 7.91 s + redeploy 15.27 s with history unchanged; backup/restore pg_dump 0.25/0.51 s
  counts match; workspace verify ok.
- Load 0 errors at 30/50 concurrent; GET p95 met; POST p95 missed; chaos worker kill 40.565 s /
  zombie 40.350 s / Redis reconcile 26.451 s / DB outage 0.444 s; 18/18 adversarial rows;
  150/150 diff compared with 44 `outcome_changed`; 28/28 threats statused; 15/15 gate reports
  complete.
- Release `v0.1.0`: workflow run `51583902850` success; GitHub release published
  2026-12-24T12:22:43Z (`agent-platform-v0.1.0.tar.gz` 80,224,377 B,
  `agent-platform-console-v0.1.0.tar.gz` 21,115,760 B, `SHA256SUMS` 208 B); downloaded tarballs
  SHA-256 matched `SHA256SUMS` (`9c8a67e9…`, `358b5548…`).

## 5. Worse than expected / known gaps

- POST `/runs` p95 missed target (469.31/695.40 ms); workspace benchmark speedup target not met.
- Compose smoke uses `EchoRunner` (sandbox runner is integration-tested only); no sandbox-in-compose proof.
- k3s untested (kind only); K8s PostgreSQL/Redis are dev-grade with example Secret; cold base image pull time not measured.
- Backup/restore measured on small/empty local data; live secret rotation not exercised; no API token authentication (single trusted caller/single tenant).
- Python dependencies use bounded ranges without hash lock; no CVE scan/SBOM/automated digest update; no penetration test or certification.
- One unreproduced 60 s queued-run delay observed during the runbook exercise; recorded, not root-caused.
- Demo MP4 is a rendered terminal-style walkthrough from live captured outputs with synthesized narration (not a raw screen recording); version-diff scene uses committed report fallback.
- Production SLO gaps remain explicitly `unmeasured`: real-provider spend, long-running production availability/telemetry/queue age.
- Nightly/dispatch heavy evidence is informational, not a PR merge gate.

## 6. Decision

- Accept the complete verification matrix **with the explicit accepted gaps above**; release
  `v0.1.0` is published (2026-12-24T12:22:43Z) as a **not production-ready** reference release
  with tagged image tarballs, checksums and notes. All M6 tasks (13/13), total tasks (95/95),
  gate reports (15/15) and the M6 acceptance gate (10/10) are complete.

## 7. Next

1. Monitor the first nightly run after `v0.1.0`; keep heavy evidence informational.
2. Revisit accepted risks: API authentication/single-tenant scope, Python dependency hash lock +
   CVE scan/SBOM, automated base-digest updates, HA/multi-host deployment, k3s test.
3. Root-cause or reproduce the 60 s queued-run delay; revisit SLO unmeasured rows after real use.
