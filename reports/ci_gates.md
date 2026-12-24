# ci_gates

| Field | Value |
|---|---|
| Report | `ci_gates` (M6 supporting evidence for PR gates G1-G5, not one of the 15 gate reports) |
| Milestone | M6 |
| Status | `complete` |
| Date | 2026-12-24 |
| Commit | M6-T05 working tree on top of `5cae074` |
| Question | Are PR gates G1-G5 explicit, bounded, deterministic and split from heavy nightly/dispatch jobs? |
| Design | [design/006-production-delivery.md](../docs/design/006-production-delivery.md) §5.6; [ADR 010](../docs/adr/010-deployment-and-ci.md) |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | GitHub Actions `ubuntu-latest`; local validation Windows 11 / Python 3.12.10; G5 subset local timer |
| Reproduce | `pytest tests/unit/test_ci_workflow.py -o addopts="" -q`; G5 locally: `pytest -m "not integration" tests/unit/test_blob_store.py tests/unit/test_workspace_snapshot.py tests/unit/test_policy_engine.py tests/unit/test_policy_service.py tests/unit/test_diff_compare.py tests/unit/test_diff_worker.py tests/unit/test_rag_tools.py tests/adversarial/test_policy_matrix.py` |
| Raw data | `reports/local/ci_gates.txt` (git-ignored) |

## 1. Gate matrix in `.github/workflows/ci.yml`

| Gate | Trigger | Job | Command / pass condition | Timeout |
|---|---|---|---|---|
| G1 | push `main`, PR | `lint-test` | `ruff check src tests scripts`; `pytest -m "not integration" --junitxml=junit.xml`; step rejects any skipped non-integration test (`ET.parse(junit.xml)` sum `skipped` == 0); console `npm ci`, `npm run lint`, `typecheck`, `test`, `build`, Playwright Chromium, `npm run e2e` | 20 min |
| G2 | push `main`, PR | `integration` | service containers `postgres:16` + `redis:7` with health checks; `alembic upgrade head`; `pytest -m integration`; sandbox subset `RUNNER=sandbox` on M1 PG/Redis suites | 25 min |
| G3 | push `main`, PR | `lint-test` (console steps) | frontend typecheck/lint/test/build/e2e in the same fast job | within G1 20 min |
| G4 | push `main`, PR | `compose-smoke` | `docker compose up -d --build`; wait `/health/ready` + `/healthz`; `python3 scripts/smoke.py` (real worker completion + console); logs on failure; `docker compose down -v` always | 20 min |
| G5 | push `main`, PR | `fast-regression` | fast deterministic subset: `test_blob_store.py`, `test_workspace_snapshot.py`, `test_policy_engine.py`, `test_policy_service.py`, `test_diff_compare.py`, `test_diff_worker.py`, `test_rag_tools.py`, `tests/adversarial/test_policy_matrix.py` with `-m "not integration"` | 10 min |
| G6 | nightly / `workflow_dispatch` | separate workflow (M6-T06) | heavy benchmarks, load, chaos, e2e | n/a here |
| G7 | tag `v*` | separate workflow (M6-T06) | tagged image build + GitHub release | n/a here |

Workflow-level hardening added: `permissions: {contents: read}`, concurrency group
`ci-<workflow>-<ref>` with `cancel-in-progress: true`, per-job `timeout-minutes`. Path filters
are deliberately not used so required checks always report a status; docs-only changes still
run the full fast PR suite (cheap because G1-G5 are fast jobs).

## 2. Measured local validation

| Check | Result |
|---|---|
| `tests/unit/test_ci_workflow.py` | 5 passed (asserts triggers/permissions/concurrency/timeouts, G1 lint+tests+skip guard+console, G2 PG16/Redis7+alembic+sandbox env, G4 compose smoke + always teardown, G5 exact fast subset and no heavy scripts) |
| JUnit skip-guard parser on a local 5-test JUnit XML | parsed 5 suites, skipped = 0 |
| G5 subset local (Windows, 8 test files) | **103 passed, 1 skipped (Windows POSIX-mode skip), 104 selected, ~3.6 s wall** (budget 10 min job timeout; on Linux CI the skipped test runs) |
| Full local Python suite before T05 | 634 non-integration (629 passed, 5 skipped), 86 integration, ruff clean |
| Console gates | unchanged since M5-T13: 45 Vitest + 22 Playwright, lint/typecheck/build green in CI |

Heavy harnesses (`scripts/load_test.py`, `scripts/bench_event_query.py`, `scripts/chaos_*.py`,
`scripts/bench_workspace.py`, full Playwright-e2e-as-nightly) are intentionally **not** in G1-G5;
they stay for G6 nightly/dispatch (M6-T06).

## 3. Limitations

- G5 is a curated deterministic subset (~104 tests, ~3.6 s locally); it overlaps G1 and exists
  as an explicit, bounded regression gate for snapshot/policy/diff semantics, not a replacement
  for the full unit suite in G1.
- The skip guard applies to the Linux `lint-test` job only; local Windows runs still show
  platform-specific skips (symlink/POSIX-mode) by design.
- G3 shares the `lint-test` job rather than being a separate status check; a failing frontend
  step fails the same required job.
- Timing/run evidence for each pushed commit lives in GitHub Actions run history and is
  summarized in `docs/STATUS.md` / `reports/final_verification.md` (M6-T13); no historical CI
  timing database is kept in the repo.
- G6/G7 are implemented in M6-T06 and are not part of this report.

## 4. Decision

- Accept M6-T05: G1-G5 are explicit, bounded jobs in `ci.yml` with read-only token
  permissions, cancellation of superseded runs and per-job timeouts; skipped Linux unit tests
  cannot be counted as a pass; heavy benchmarks remain outside PR gates.

## 5. Gate checklist (M6-T05)

- [x] G1 lint + unit/API + console gates with no-skip-as-pass guard
- [x] G2 integration with postgres:16 + redis:7 and sandbox subset
- [x] G3 frontend lint/typecheck/test/build/e2e in CI
- [x] G4 compose smoke with health wait, smoke script and always teardown
- [x] G5 explicit fast deterministic regression job (snapshot/policy/diff, <=10 min timeout)
