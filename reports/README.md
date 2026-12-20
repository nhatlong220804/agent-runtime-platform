# Reports — Evidence Index

Every report answers the same four questions in the same order: **Measured / Worse than expected /
Decision / Next** (see [`docs/REPORT_TEMPLATE.md`](../docs/REPORT_TEMPLATE.md)). A report with no
measurements yet is `in progress`, not passed. Numbers in the README or docs must link to a report here.

**Status (2026-12-17): 2 of 15 reports complete (`m1-verification.md`, `m2-environment.md`);
`sandbox_security.md` and `snapshot_benchmark.md` are in progress (snapshot report has T09 pilot
results; full 20k–50k matrix pending). All other reports `not started`.**

## Milestone gate reports

| Report | Milestone | Question it answers | Gate status | Headline |
|---|---|---|---|---|
| [m1-verification.md](m1-verification.md) | M1 | Do durable, idempotent runs execute through API → PostgreSQL → Redis → worker with tests? | complete — 8/8 gate checks | 80 unit/API + 12 PG/Redis integration tests green; compose smoke green in CI; local Docker absent |
| [m2-environment.md](m2-environment.md) | M2 | What Docker/CPU/RAM/disk does the benchmark environment actually have? | complete — M2-T01 | Docker Desktop 4.103.0 / Engine 29.10.2 / WSL2, cgroup v2, overlayfs; i5-13400F, 31.8 GiB host (16 vCPU / 15.54 GiB VM), NVMe NTFS; local compose smoke passed |
| [snapshot_benchmark.md](snapshot_benchmark.md) | M2 | Is content-addressed snapshot/restore faster than copy/tar on 20k-50k files, and where is it not? | in progress — T09 pilot | Pilot 1,500 files / 30% dupes / 3 reps: cold dedup slower than copy/tar; incremental_warm snapshot 437 ms vs copy 710 ms but tar 126 ms; M2-T11 profile found pathlib/mkdir hotspots and cut 20k container cProfile 3.79→1.84 s snapshot / 3.42→1.69 s restore; full 20k–50k matrix pending |
| [sandbox_security.md](sandbox_security.md) | M2 | Are isolation controls and path/integrity invariants verified? | in progress | 17 Docker integration tests pass (controls, mapping, bounded output, signals); manifest v1 (34 passed, 1 skipped locally); blob store/fail-closed restore (21 cases, 1 skip locally); 23 restore fixture/property cases (20 passed, 3 skipped locally); T09 optimisation candidates tested; full benchmark/profile in snapshot_benchmark |
| [load_test.md](load_test.md) | M3 | What are API p95, queue wait and e2e run times at 30-50 concurrent runs? | not started | — |
| [chaos.md](chaos.md) | M3 | How long is recovery after worker kill; do zombie/Redis/duplicate-scheduler cases behave as designed? | not started | — |
| [event_query.md](event_query.md) | M3 | What is the query plan and p95 for paginated event/history queries at 100k events? | not started | — |
| [m3-observability.md](m3-observability.md) | M3 | Do traces per attempt, low-cardinality metrics and JSON logs correlate correctly? | not started | — |
| [policy_adversarial.md](policy_adversarial.md) | M4 | Does every adversarial row behave as specified (expected vs actual)? | not started | — |
| [model_cost.md](model_cost.md) | M4 | Are per-run budgets pre-checked, post-accounted, versioned and honest about unknown? | not started | — |
| [version_diff.md](version_diff.md) | M5 | Do two real RAG versions produce a paired, explainable diff (≥1 regression or honest negative)? | not started | — |
| [console_e2e.md](console_e2e.md) | M5 | Do run list, timeline and diff work in Playwright incl. states and a11y basics? | not started | — |
| [clean_start.md](clean_start.md) | M6 | Can a newcomer go from fresh checkout to healthy + smoke run in ≤ 10 min? | not started | — |
| [final_verification.md](final_verification.md) | M6 | Does the complete verification matrix pass (incl. kind and rollback)? | not started | — |
| [release_review.md](release_review.md) | M6 | Threat review, rollback drill, known limitations, release notes evidence | not started | — |

## Reproduce commands (fill as scripts land)

```text
python scripts/load_test.py --concurrency 30,50 --requests 200      # after stack is up
python scripts/bench_workspace.py --files 20000 --dupes 0.3
python scripts/bench_event_query.py --rows 100000
# exact commands are recorded inside each report's header
```

Raw data from benchmark/load/chaos runs lives under `reports/local/` (git-ignored). Each report
names the raw-data path and the environment line (CPU/RAM/disk/filesystem/cache/limits) of the
machine that produced it.
