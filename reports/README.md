# Reports — Evidence Index

Every report answers the same four questions in the same order: **Measured / Worse than expected /
Decision / Next** (see [`docs/REPORT_TEMPLATE.md`](../docs/REPORT_TEMPLATE.md)). A report with no
measurements yet is `in progress`, not passed. Numbers in the README or docs must link to a report here.

**Status (2026-12-24): 13 of 15 gate reports complete (`m1-verification.md`, `m2-environment.md`,
`snapshot_benchmark.md`, `sandbox_security.md`, `m3-observability.md`, `load_test.md`,
`event_query.md`, `chaos.md`, `policy_adversarial.md`, `model_cost.md`,
`version_diff.md`, `console_e2e.md`, `clean_start.md`); supporting samples
`m4-audit_sample.md` (M4-T14), `image_audit.md` (M6-T02), `k8s_apply.md` (M6-T03/T04),
`ci_gates.md` (M6-T05) and `heavy_ci.md` (M6-T06) are complete (not one of the 15 gate reports);
remaining 2 gate reports belong to M6.**

## Milestone gate reports

| Report | Milestone | Question it answers | Gate status | Headline |
|---|---|---|---|---|
| [m1-verification.md](m1-verification.md) | M1 | Do durable, idempotent runs execute through API → PostgreSQL → Redis → worker with tests? | complete — 8/8 gate checks | 80 unit/API + 12 PG/Redis integration tests green; compose smoke green in CI; local Docker absent |
| [m2-environment.md](m2-environment.md) | M2 | What Docker/CPU/RAM/disk does the benchmark environment actually have? | complete — M2-T01 | Docker Desktop 4.103.0 / Engine 29.10.2 / WSL2, cgroup v2, overlayfs; i5-13400F, 31.8 GiB host (16 vCPU / 15.54 GiB VM), NVMe NTFS; local compose smoke passed |
| [snapshot_benchmark.md](snapshot_benchmark.md) | M2 | Is content-addressed snapshot/restore faster than copy/tar on 20k-50k files, and where is it not? | complete — full matrix + profile | 20k/50k × dupes 0/30/70%, 5 reps, Linux container: tar fastest baseline on snapshot+restore; incremental_warm snapshot 31–35% faster than copy but slower than tar; cold CAS slower than copy/tar; dedup stored bytes = unique bytes (70.5% less than copy at 70% dupes/50k); ≥40–60% target not met; no speedup claim |
| [sandbox_security.md](sandbox_security.md) | M2 | Are isolation controls and path/integrity invariants verified? | complete | 21 Docker integration tests (isolation controls incl per-attempt bind workspace; fact mapping; bounded output; signals; workspace restore/snapshot + escaping symlink rejection) + manifest/blob store/restore/fixture suites (34+21+23 cases) + M1 integration under RUNNER=sandbox in CI |
| [load_test.md](load_test.md) | M3 | What are API p95, queue wait and e2e run times at 30-50 concurrent runs? | complete — 30/50 concurrent (M3-T13) | Compose stack, 0 errors, 30/30 + 50/50 succeeded: GET /runs p95 16.26/26.16 ms, GET /runs/{id} p95 13.61/23.27 ms (met <=150-200 ms); POST /runs p95 469.31/695.40 ms **missed**; queue wait p95 8.84/14.82 s, e2e p95 9.12/15.10 s single worker; SSE terminal-drain race fixed (BUG-017) |
| [chaos.md](chaos.md) | M3 | How long is recovery after worker kill; do zombie/Redis/duplicate-scheduler cases behave as designed? | complete — M3-T15 + M3-T16 | Worker kill → `run.recovered` 40.565 s (<60 s target), attempt 2 start 42.517 s, terminal 52.862 s; zombie 40.350 s with stale heartbeat/complete_success rejected and events unchanged; Redis crash restart lost 4 queue jobs, reconciler re-enqueued all once (attempt 1 success, 26.451 s workers start→terminal); duplicate scheduler 2 workers → 1 cron run (+200.7 ms); DB outage readiness 503 database=error/live 200 recovered 0.444 s + new run ok; poison max_attempts=2 failed lease_expired, no attempt 3; RetryScheduler failover (BUG-018) + retry-time ceiling (BUG-019) |
| [event_query.md](event_query.md) | M3 | What is the query plan and p95 for paginated event/history queries at 100k events? | complete — 100k events (M3-T14) | 5,000 runs / 100,000 events; all six HTTP scenarios p95 6.9–11.6 ms (< 200 ms met); deep offset 11.61 ms vs deep cursor 6.96 ms; EXPLAIN plans use `ix_run_events_run_seq` and `ix_runs_status_lease_expires`; no index migration needed |
| [m3-observability.md](m3-observability.md) | M3 | Do traces per attempt, low-cardinality metrics and JSON logs correlate correctly? | complete — telemetry sanity (M3-T10..T12) | Span tree `run.create`→`queue.enqueue`→`worker.claim`→`sandbox.execute`→`worker.complete` with run_id/attempt attrs + RQ job meta traceparent + `runs.trace_id`; 10 metric names with bounded labels, `/metrics` sample 64 lines (<=350 test bound), forbidden labels absent; scripted event taxonomy incl. reaper recovery; JSON log sample redacted |
| [m4-audit_sample.md](m4-audit_sample.md) | M4 (supporting) | Does history/audit expose actor/run/attempt/tool/version/decision/reason without raw data or secrets? | complete - M4-T14 supporting evidence (not counted in 15 gate reports) | 4 audit rows + 3 history rows captured from deterministic in-memory run; redacted legacy meta + summary proof; 3 API + 1 unit script + 1 PG tests; unknown/malformed run 404; 506 non-integration / 78 integration local |
| [policy_adversarial.md](policy_adversarial.md) | M4 | Does every adversarial row behave as specified (expected vs actual)? | complete - M4-T15, real-injection extended M4-T16 | 18/18 matrix rows pass (100%); real `RagToolAdapter.search_policy` injected output stays data, policy unchanged, follow-on `query_sql` denied (T16); policy latency p50 0.0162 ms / p95 0.0200 ms (<10 ms budget); fail-closed 1/1; approval rows 9-13 incl. PG concurrent 409; audit 4/4; rate limit default 20 per (run,tool); 530 non-integration (525 passed, 5 Windows skips) / 79 integration local |
| [model_cost.md](model_cost.md) | M4 | Are per-run budgets pre-checked, post-accounted, versioned and honest about unknown? | complete - M4-T17 | deterministic `FakeModelProvider` pricing `v1` (USD/1k: in 1.0/out 2.0): 8 scenarios byte-identical sample; inside budget 60/20 => cost 0.100000; 3 pre-check refusals (tokens_in/tokens_out/cost) called=false provider calls 0 budget unchanged; 2 post overruns 80/60 => cost 0.200000, text withheld, overruns=1; missing/partial usage => tokens_unknown true, cost NULL, budget unchanged; no paid API call (HTTP provider contract via MockTransport); 530 non-integration (525 passed, 5 Windows skips) / 79 integration |
| [version_diff.md](version_diff.md) | M5 | Do two real RAG versions produce a paired, explainable diff (>=1 regression or honest negative)? | complete - M5-T12/T13 | diff `3628da47...`: baseline `min_overlap=0.3` vs candidate `0.95` on full 150-question golden set; both 150/150 succeeded, 150 compared, 0 excluded, 44 `outcome_changed` (all answered->refused, answered 120->76), 30 unanswerable refused both, 0 new/fixed failures, 1 `latency_regression` (q-057 31->97 ms, single sample), cost/tokens null with 150 unknown; ~48.6 s |
| [console_e2e.md](console_e2e.md) | M5 | Do run list, timeline and diff work in Playwright incl. states and a11y basics? | complete - M5-T11/T13 | console lint/typecheck clean, 45 Vitest, 22 Playwright (10 axe/keyboard, 0 WCAG A/AA violations light/dark), build JS 309.53 kB / 93.67 kB gzip, bundle scan 0 secret/HTML findings; static console service in compose smoke (local + CI) |
| [heavy_ci.md](heavy_ci.md) | M6 (supporting) | Do nightly/dispatch heavy harnesses (G6) run and upload artifacts, and does the tag release workflow (G7) build tagged images + release notes? | complete - M6-T06 | `.github/workflows/nightly.yml` (cron 02:17 UTC + dispatch): workspace-benchmark 6/6 combos verified (20k-50k x 0/30/70% dupes; ~25 min), load 30/50 0 errors (POST p95 320/543 ms, GET p95 9.9-14.8 ms), chaos all pass incl. AOF Redis preserved 4 jobs attempt 1 once (worker kill 40.074 s, zombie 40.43 s), Playwright 22 pass; `summary` artifact indexes 9 files; run `51566753118` success. `release.yml` tag `v*`/dispatch builds `agent-platform:<ref>` + console, tarballs + `SHA256SUMS` + notes from verification matrix; dispatch dry-run `51563984567` success, no release created; first tag release at M6-T13; fixed missing console build + AOF chaos expectation |
| [ci_gates.md](ci_gates.md) | M6 (supporting) | Are PR gates G1-G5 explicit, bounded, deterministic and split from heavy nightly/dispatch jobs? | complete - M6-T05 | explicit `lint-test` (G1+G3, skip guard rejects any skipped unit test on Linux), `integration` (G2 PG16/Redis7 + sandbox subset), `compose-smoke` (G4 + always teardown), new `fast-regression` (G5 8-file snapshot/policy/diff subset, local 103 passed 1 Windows skip ~3.6 s, 10 min timeout); read-only permissions, concurrency cancel-in-progress, 20/25/20/10 min job timeouts; G6/G7 remain M6-T06 |
| [k8s_apply.md](k8s_apply.md) | M6 (supporting) | Do the K8s manifests apply on kind with probes green, migration Job succeeded and one smoke run? | complete - M6-T03/T04 | `deploy/k8s/` Kustomize: namespace, ConfigMap, example-generated Secret, postgres/redis StatefulSets (PVCs, probes, resources), `migrate` Job (wait-for-postgres -> `alembic upgrade head`), api/worker/diff-worker Deployments (wait-for-migration initContainer, probes, read-only rootfs, non-root 10001), console NodePort; kind v0.31.0 single node K8s v1.35.0: apply -> steady state 30.6 s, 0 restarts, migrate 1/1, 3 PVCs Bound, smoke exit 0 + console proxy 200; k3s untested |
| [image_audit.md](image_audit.md) | M6 (supporting) | Are the application and console images multi-stage, non-root, digest-pinned, secret-free and lean? | complete - M6-T02 | app `/opt/venv` builder -> runtime `USER 10001:10001` (`id -u` 10001, 11 layers, ~353 MB), console Node 22 build -> nginx-unprivileged `USER 101:101` (`id -u` 101, 13 layers, ~74.6 MB); digest-pinned bases in Dockerfiles + compose; `docker history` 0 secret hits (21/34 entries); compose smoke green with pinned images |
| [clean_start.md](clean_start.md) | M6 | Can a newcomer go from fresh checkout to healthy + smoke run in ≤ 10 min? | complete - M6-T01 | Windows 11/Docker Desktop; no-cache rebuild 25.7 s + start 18.7 s to all 6 services healthy + smoke 0.8 s = 45.3 s (≤ 10 min met; base images warm); migrate exit 0; console/worker/diff-worker healthchecks exercised; Prometheus optional profile target up; compose smoke uses EchoRunner (sandbox in compose not claimed) |
| [final_verification.md](final_verification.md) | M6 | Does the complete verification matrix pass (incl. kind and rollback)? | not started | — |
| [release_review.md](release_review.md) | M6 | Threat review, rollback drill, known limitations, release notes evidence | not started | — |

## Reproduce commands

```text
python scripts/load_test.py --base-url http://127.0.0.1:8000 --concurrency 30,50 --runs 0 --work-seconds 0.25 --seed 42 --warmup 2 --output reports/local/load-matrix.json
python scripts/seed_events.py --events 100000 --runs 5000 --heavy-events 20000 --seed 42 --reset
python scripts/bench_event_query.py --base-url http://127.0.0.1:8001 --iterations 60 --sample-runs 20 --seed 42 --target-ms 200 --output reports/local/event_query.json
python scripts/chaos_worker.py --project agent-platform-m3 --base-url http://127.0.0.1:8000 --scenario both --output reports/local/chaos-worker.json
python scripts/chaos_resilience.py --project agent-platform-m3 --base-url http://127.0.0.1:8000 --scenario all --output reports/local/chaos-resilience.json
.venv\Scripts\python.exe scripts/model_cost_sample.py --output reports/local/model_cost.json
.venv\Scripts\python.exe scripts\run_real_version_diff.py --base-url http://127.0.0.1:8000 --preregister reports/local/version_diff_preregistration.json --output reports/local/version_diff.json --timeout 900
cd console && npm ci && npm run lint && npm run typecheck && npm test && npm run build && npm run e2e
docker compose up -d --build
API_BASE_URL=http://localhost:8000 CONSOLE_BASE_URL=http://localhost:8088 python scripts/smoke.py
docker compose down -v --remove-orphans --rmi local && docker compose build --no-cache && docker compose up -d
docker build -t agent-platform:audit . && docker build -t agent-platform-console:audit console
docker compose --profile prometheus up -d prometheus
kubectl apply -k deploy/k8s && kubectl -n agent-platform get pods,jobs,svc,pvc
.venv\Scripts\python.exe -m pytest -o addopts="" -q tests\unit\test_ci_workflow.py
gh workflow run nightly.yml --ref main && gh workflow run release.yml --ref main -f note="dispatch validation"
docker run --rm -v "$PWD:/repo" -e PYTHONPATH=/repo/src -w /repo python:3.12-slim python /repo/scripts/run_bench_matrix.py --sizes 20000,50000 --dupes 0,0.3,0.7 --seed 42 --repetitions 5 --warmup 1 --jobs 2 --verify first --dataset-root /tmp/bench-datasets --out-dir /repo/reports/local/bench-matrix
# exact commands and environment lines are recorded inside each report header
```

Raw data from benchmark/load/chaos runs lives under `reports/local/` (git-ignored). Each report
names the raw-data path and the environment line (CPU/RAM/disk/filesystem/cache/limits) of the
machine that produced it.
