# event_query

| Field | Value |
|---|---|
| Report | `event_query` |
| Milestone | M3 — Triggers, Observability and Crash Recovery |
| Status | complete — 100k-event seeded query benchmark (M3-T14) |
| Date | 2026-12-20 |
| Question | What is the query plan and p95 for paginated event/history queries at 100k events? |
| Design | [docs/design/003-scheduler-observability-recovery.md](../docs/design/003-scheduler-observability-recovery.md), [docs/milestones/M3-scheduler-observability-recovery.md](../docs/milestones/M3-scheduler-observability-recovery.md) |
| Environment | Host Windows 11 Pro (i5-13400F, 16 logical CPUs, 31.8 GiB RAM); uvicorn API host process (Python 3.12.10) on `127.0.0.1:8001`; PostgreSQL 16-alpine in Docker Desktop WSL2 VM (16 vCPU / 15.54 GiB) over localhost TCP; Redis 7-alpine; 5,000 runs / 100,000 events (1 heavy run with 20,000 events, other 4,999 runs with 16–17 events each); statuses succeeded 3,334 / failed 833 / queued 417 / timed_out 416; seed 42; 60 HTTP iterations per scenario; 200 ms target; **no container CPU/RAM limits set**; no manual VACUUM ANALYZE run |
| Reproduce | `python scripts/seed_events.py --database-url $env:DATABASE_URL --events 100000 --runs 5000 --heavy-events 20000 --seed 42 --reset`; start API with `uvicorn agent_platform.api.app:create_app --factory --host 127.0.0.1 --port 8001` and the same `DATABASE_URL`/`REDIS_URL`; `python scripts/bench_event_query.py --base-url http://127.0.0.1:8001 --database-url $env:DATABASE_URL --iterations 60 --sample-runs 20 --seed 42 --target-ms 200 --output reports/local/event_query.json` |
| Raw data | `reports/local/event_query.json` (git-ignored local raw JSON: per-scenario samples, `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plans, dataset metadata) |
| Commit | M3-T14 commit (seed/bench scripts measured in working tree) |

## 1. Measured

Seeded dataset: **5,000 runs** and **100,000 `run_events` rows** (one heavy run with 20,000
events; 20 runs sampled for normal history requests; heavy-run deep offset `18979`, deep cursor
`after_seq=18999`). Percentiles use nearest-rank on retained raw samples. HTTP latency is
client-observed duration in milliseconds over 60 sequential requests per scenario; every scenario
returned 0 errors.

| Scenario | p50 ms | p95 ms | p99 ms | Target (< 200 ms p95) | Result |
|---|---:|---:|---:|---|---|
| `GET /runs/{id}/events?limit=20` (normal run first page) | 6.026 | **8.259** | 18.866 | p95 < 200 ms | met |
| `GET /runs/{id}/events?limit=20&after_seq=5` (cursor page) | 6.004 | **6.906** | 7.277 | p95 < 200 ms | met |
| `GET /runs/{heavy}/events?limit=20&offset=18979` (deep offset) | 10.427 | **11.609** | 12.772 | p95 < 200 ms | met |
| `GET /runs/{heavy}/events?limit=20&after_seq=18999` (deep cursor) | 6.048 | **6.958** | 7.692 | p95 < 200 ms | met |
| `GET /runs?status=succeeded&limit=20` (filtered list, 3,334 rows) | 7.281 | **8.070** | 9.720 | p95 < 200 ms | met |
| `GET /runs?status=failed&limit=20` (filtered list, 833 rows) | 5.725 | **7.886** | 9.340 | p95 < 200 ms | met |

### `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` plan summary

Copied from `reports/local/event_query.json`; actual total time is the root node's
`Actual Total Time` in milliseconds.

| Statement | Plan shape (top nodes) | Index used | Actual total time |
|---|---|---|---:|
| Event history page (`run_id`, `seq > after_seq`, `ORDER BY seq LIMIT 20`) | `Limit` → `Index Scan` on `run_events` | `ix_run_events_run_seq` | 0.026 ms |
| Deep offset event page (`offset=18979`, heavy run) | `Limit` → `Index Scan` on `run_events` | `ix_run_events_run_seq` | 2.702 ms (index scan 2.203 ms scanning offset rows) |
| Deep cursor event page (`after_seq=18999`, heavy run) | `Limit` → `Index Scan` on `run_events` | `ix_run_events_run_seq` | 0.024 ms |
| Filtered run list (`status=succeeded ORDER BY created_at DESC, id DESC LIMIT 20`) | `Limit` → `Sort` → `Index Scan` on `runs` | `ix_runs_status_lease_expires` | 1.174 ms (sort 1.172 ms, index scan 0.588 ms) |
| Filtered run count (`count(*) WHERE status=succeeded`) | `Aggregate` → `Index Only Scan` on `runs` | `ix_runs_status_lease_expires` | 0.539 ms |

- All queried statements use indexes; no sequential scan appears in the captured plans. The
  event-history query uses `ix_run_events_run_seq (run_id, seq)`; the filtered run list and count
  use the leading `status` column of `ix_runs_status_lease_expires (status, lease_expires_at)`
  (planner chose it over `ix_runs_status`, which also exists for status).
- Deep offset is measurable slower than cursor at the same data position (HTTP p95 11.61 ms vs
  6.96 ms; EXPLAIN 2.702 ms vs 0.024 ms) because offset scans the skipped index entries; cursor
  pagination by `after_seq` stays flat.

## 2. Worse than expected

- Deep offset scans 18,979 index entries on the 20k-event heavy run (2.203 ms index scan, HTTP
  p95 11.61 ms), about 1.7× the deep-cursor HTTP p95 (6.96 ms) and ~100× the cursor EXPLAIN time.
  It is still far under the 200 ms target at this scale, but confirms the cursor API is the
  preferred deep-pagination path.
- Filtered run list needs a `Sort` after the status index scan rather than an index-ordered scan;
  with 5,000 runs and 3,334 succeeded rows the sort is 1.172 ms and HTTP p95 8.07 ms, so no index
  change was justified for M3.
- The benchmark was run without an explicit `VACUUM ANALYZE` after seeding (fresh truncate +
  bulk insert), and the API ran as a host process talking to a containerized PostgreSQL over
  localhost TCP rather than the compose API container; numbers are not a production hardware or
  multi-node claim.

## 3. Decision

Target (< 200 ms p95 for paginated history and filtered list) is **met** with wide margin on the
100k-event dataset; **no schema/index migration change** is made in M3. Existing indexes
`ix_run_events_run_seq` and `ix_runs_status_lease_expires`/`ix_runs_status` are used. Report notes
two follow-ups rather than changing them now: `run_events` has both a unique constraint index and
an explicit `(run_id, seq)` index on the same columns (redundant maintenance cost to review in
M6), and a composite `(status, created_at DESC, id DESC)` run index could avoid the small sort if
the runs table grows substantially. Cursor `after_seq` remains the documented deep-history path.

## 4. Next

1. M3-T15 — chaos worker kill mid-run: recovery timeline from raw timestamps, zombie immunity
   asserted; complete `reports/chaos.md`.
2. M3-T16..T17 — Redis restart, duplicate scheduler, DB outage readiness; ADR 004/005/007
   acceptance + Spec vs reality + M3 gate close.
3. M6 follow-up — review redundant `run_events` indexes, optional run-list composite index, and
   re-run query benchmark against compose API container with explicit limits.

## 5. Limitations

This report measures sequential HTTP requests against one seeded PostgreSQL 16 instance (5,000 runs
/ 100,000 events, tiny JSON details) from a host uvicorn process over localhost TCP, with 60
samples per scenario and no manual `ANALYZE`; it does not establish latency under concurrent query
load, at multi-million event scale, with large event payload details, or on production hardware.
`EXPLAIN` plans are from the captured JSON for representative parameter values, not every possible
`status`/run id.

## 6. Gate checklist (from milestone doc)

- [x] 100k-event query performance and indexing are measured — 100,000 events / 5,000 runs seeded
  (`scripts/seed_events.py`), HTTP p95 6.9–11.6 ms across history/cursor/offset/filtered-list
  scenarios, EXPLAIN ANALYZE plans captured showing `ix_run_events_run_seq` and
  `ix_runs_status_lease_expires` index scans, raw JSON `reports/local/event_query.json`.
- [x] p95 target < 200 ms met or recorded — all six scenarios met p95 < 200 ms (max p95 11.61 ms,
  deep offset on 20k-event heavy run); report states the measurement environment and limitations.
