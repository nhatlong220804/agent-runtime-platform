# heavy_ci

| Field | Value |
|---|---|
| Report | `heavy_ci` (M6 supporting evidence for G6 nightly/dispatch heavy workflow and G7 release workflow, not one of the 15 gate reports) |
| Milestone | M6 |
| Status | `complete` |
| Date | 2026-12-24 |
| Commit | `7ba67ca` (nightly run `51566753118`); release dry-run `e7a45ec` (run `51563984567`) |
| Question | Do the nightly/dispatch heavy harnesses (G6) run unattended and upload artifacts, and does the tag release workflow (G7) build tagged images and assemble release evidence? |
| Design | [design/006-production-delivery.md](../docs/design/006-production-delivery.md) §5.6; [ADR 010](../docs/adr/010-deployment-and-ci.md) |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | GitHub Actions `ubuntu-latest` (4 vCPU), Docker Compose stack built on runner, Node 22 + Playwright Chromium; local Windows 11 / Python 3.12.10 for unit checks |
| Reproduce | `gh workflow run nightly.yml --ref main`; `gh workflow run release.yml --ref main -f note="dispatch validation"`; artifacts via `gh run download <id> -n nightly-summary` |
| Raw data | `reports/local/nightly-dispatch/run51566753118/` and `reports/local/release-dispatch/` (git-ignored) |

## 1. Workflows

### G6 `.github/workflows/nightly.yml` (`schedule` `17 2 * * *` + `workflow_dispatch`)

Read-only permissions, non-cancelling concurrency group `nightly-<ref>`. Jobs:

| Job | Timeout | What it runs | Artifact |
|---|---|---|---|
| `workspace-benchmark` | 90 min | `pip install -e ".[dev]"`; `python scripts/run_bench_matrix.py --out-dir reports/local/nightly/benchmark` (full 20k/50k files x 0/30/70% dupes matrix, 5 timed reps, all methods, verify every restore) | `nightly-benchmark` (6 JSON files) |
| `load-test` | 45 min | `docker compose up -d --build`; wait `/health/ready` + console `/healthz`; `scripts/load_test.py --base-url http://127.0.0.1:8000 --concurrency 30,50 --runs 0 --work-seconds 0.25 --seed 42 --warmup 2`; compose logs on failure; `docker compose down -v` always | `nightly-load` (`load-matrix.json`) |
| `chaos` | 60 min | compose up `--scale worker=2 --scale diff-worker=1`; wait readiness; `scripts/chaos_worker.py --project agent-platform --scenario both`; `scripts/chaos_resilience.py --project agent-platform --scenario all`; logs on failure; teardown always | `nightly-chaos` (worker + resilience JSON) |
| `console-e2e` | 20 min | `npm ci`; `npx playwright install --with-deps chromium`; `npm run build`; `npm run e2e` | `nightly-e2e` (upload warns if `console/test-results` absent) |
| `summary` | 10 min | download `nightly-*` artifacts; `python scripts/nightly_summary.py` builds markdown table of artifact files + run URL/commit/ref; append to `$GITHUB_STEP_SUMMARY`; upload summary | `nightly-summary` (`nightly_summary.md`) |

### G7 `.github/workflows/release.yml` (`push` tags `["v*"]` + `workflow_dispatch`)

`permissions: contents: write`, concurrency `release-<ref>`, 30 min timeout. Steps: checkout;
verify `reports/final_verification.md`, `reports/release_review.md`, `CHANGELOG.md` are non-empty
(only on `v*` tag); `docker build -t agent-platform:<ref>` and
`agent-platform-console:<ref>`; `docker save | gzip` both images + `sha256sum`; assemble
`release_notes.md` from the verification matrix + review; upload `dist/` + notes artifact;
on tag push only, `gh release create <ref> <tarballs> dist/SHA256SUMS --notes-file ... --verify-tag`
with the workflow `GITHUB_TOKEN`. `workflow_dispatch` is a build/notes validation dry-run with
no release creation.

## 2. Measured runs

### G6 nightly dispatch — run `51566753118` (commit `7ba67ca`), conclusion **success**

| Job | Duration (UTC) | Wall time | Result |
|---|---|---|---|
| `workspace-benchmark` | 10:35:11 -> 11:00:25 | ~25.2 min | success |
| `load-test` | 10:35:11 -> 10:36:48 | ~1.6 min | success |
| `chaos` | 10:35:12 -> 10:40:46 | ~5.6 min | success |
| `console-e2e` | 10:35:13 -> 10:36:09 | ~0.9 min | success |
| `summary` | 11:00:32 -> 11:00:38 | ~0.1 min | success |

Total workflow wall time ~25.5 min (dominated by the full workspace benchmark); artifacts
uploaded: `nightly-benchmark` (6 files), `nightly-load` (1), `nightly-chaos` (2),
`nightly-summary` (1 markdown indexing 9 files). `nightly-e2e` had no files to upload because
all Playwright tests passed and the config keeps traces only on failure.

- **Workspace benchmark:** all 6 combinations succeeded, every restore byte-equivalent
  (30 verified restores per combo); 20k runs ~136-143 s each, 50k runs ~339-358 s each.
  Example 50k/dupes-0: tar snapshot p50 446.75 ms, incremental_warm p50 1535.491 ms, copy p50
  2776.527 ms; 50k/dupes-70 tar snapshot p50 436.447 ms. `packing` remains explicitly excluded
  (not implemented) in every combo.
- **Load test (composite runner):** 30 concurrent: 30/30 runs, 0 HTTP errors, 10.367 s,
  POST `/runs` p95 320.417 ms, GET `/runs` p95 11.8275 ms, GET `/runs/{id}` p95 9.8995 ms;
  50 concurrent: 50/50 runs, 0 HTTP errors, 17.53 s, POST p95 543.1254 ms, GET `/runs` p95
  14.8155 ms, GET `/runs/{id}` p95 12.161 ms. Informational only; not a PR gate and not
  comparable to the controlled-host M3 numbers.
- **Chaos:** worker kill recovery **40.074 s** (`run.recovered` `lease_expired`), zombie
  freeze **40.43 s**, both passed; Redis restart **passed** under M6 AOF: all 4 queued jobs
  preserved (`queue_jobs_preserved_on_restart=true`, no reconciler records) and all runs
  succeeded attempt 1 exactly once (9.349 s); duplicate scheduler passed (41.447 s); DB outage
  passed (4.238 s); poison passed (84.804 s).
- **Playwright e2e:** 22 tests passed in ~56 s job wall (`npm run build` then `npm run e2e`).

### G7 release dispatch dry-run — run `51563984567` (commit `e7a45ec`), conclusion **success**

Built `agent-platform:main` and `agent-platform-console:main`, saved tarballs
(`dist/agent-platform-main.tar.gz` ~80.2 MB, `dist/agent-platform-console-main.tar.gz`
~21.1 MB) + `SHA256SUMS` + `release_notes.md` (~3.1 KB, includes the current
`final_verification.md` and `release_review.md` placeholders) and uploaded artifact
`release-main`. "Verify release evidence present" and "Create GitHub release" were **skipped**
(conditions require `refs/tags/v*` pushed); `gh release list` remained empty.

## 3. Problems encountered and fixed

- First nightly run (`51563979227`, commit `e7a45ec`) exposed two real bugs:
  1. `console-e2e` failed because the nightly job ran `npm run e2e` without `npm run build`;
     the mock server serves `console/dist/`, which only exists after a build. Added the build
     step and a workflow unit assertion on ordering (`7ba67ca`).
  2. `chaos` failed in `redis_restart`: the M3 script required `queue_jobs_lost_on_restart`
     and reconciler logs, but M6-T01 compose enables Redis AOF (`--appendonly yes`), so all 4
     queued jobs survived the restart and nothing needed reconciliation. Updated
     `scripts/chaos_resilience.py` to accept either lossy Redis (jobs lost -> reconciler logs
     every run) or AOF Redis (jobs preserved exactly once -> no reconciliation records) while
     still requiring all runs succeed attempt 1 once; added `redis_restart_recovery_valid`
     unit test. This is a documented behaviour change from the M3 recorded run, not a pass
     over a failure.
- The first run was cancelled after diagnosing both issues; the fixed run `51566753118` is
  the recorded evidence.

## 4. Limitations

- G6 numbers come from shared GitHub-hosted `ubuntu-latest` runners (4 vCPU) and are
  informational artifacts, not performance gates or controlled-host baselines (ADR 010).
- The nightly `console-e2e` upload step produces no artifact on green runs (Playwright config
  uses the `list` reporter and retains traces only on failure); the passing run log is the
  e2e evidence. PR gate `lint-test` still runs the same 22 Playwright tests on every push.
- G7 dispatch validation does not create a GitHub release; the tag `v*` path (including
  release evidence check and `gh release create`) is first exercised at the v0.1.0 tag in
  M6-T13. Tagged images are saved as workflow artifacts, not pushed to a container registry.
- Nightly `workspace-benchmark` runs the full 20k/50k matrix (~25 min) and includes
  `packing` exclusions inherited from M2; it does not compare absolute thresholds.
- Nightly `load-test`/`chaos` use the compose smoke runner (`EchoRunner` worker, no sandboxed
  indicator) and dev-grade in-cluster services, matching M6-T01 limitations.
- `workflow_dispatch` on `release.yml` builds `main`-tagged images; only push tags are
  release-eligible.

## 5. Decision

- Accept M6-T06: G6 is dispatchable/nightly, runs all four heavy harness families, uploads
  artifacts and a markdown summary; G7 builds tagged images, packs checksums/notes and is
  ready to create the release on a `v*` tag (validated by dispatch dry-run, release creation
  deferred to the v0.1.0 tag at M6-T13).

## 6. Gate checklist (M6-T06)

- [x] G6 nightly + `workflow_dispatch` workflow, all four heavy job families green via
      dispatch (`51566753118`), artifacts uploaded, summary artifact generated
- [x] G6 heavy jobs separate from PR gates (timeouts 90/45/60/20/10 min; no PR trigger)
- [x] G7 tag `v*` release workflow builds tagged app/console images, packs `SHA256SUMS` +
      notes from verification matrix, uploads artifacts, creates GitHub release on tag push
- [ ] G7 actual release creation from `v0.1.0` tag — tracked in M6-T13 release checklist
