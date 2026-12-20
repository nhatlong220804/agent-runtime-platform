# load_test

| Field | Value |
|---|---|
| Report | `load_test` |
| Milestone | M3 — Triggers, Observability and Crash Recovery |
| Status | complete — 30/50 concurrent runs measured (M3-T13) |
| Date | 2026-12-20 |
| Question | What are API p95, queue wait and end-to-end run times at 30-50 concurrent runs? |
| Design | [docs/design/003-scheduler-observability-recovery.md](../docs/design/003-scheduler-observability-recovery.md), [docs/milestones/M3-scheduler-observability-recovery.md](../docs/milestones/M3-scheduler-observability-recovery.md) |
| Environment | Host Windows 11 Pro (i5-13400F, 16 logical CPUs, 31.8 GiB RAM); load generator host Python 3.12.10 with `httpx`; Docker Desktop 4.103.0 WSL2 VM 16 vCPU / 15.54 GiB; compose project `agent-platform-m3` (1 API `uvicorn`, 1 RQ worker, PostgreSQL 16-alpine, Redis 7-alpine); **no compose CPU/RAM limits set**; warm-up 2 sequential runs; start pattern burst of N concurrent `POST /runs` plus 2 back-to-back `GET /runs` / `GET /runs/{id}` probe loops; `work_seconds=0.25`, `max_attempts=1`, `timeout_seconds=60`, `seed=42`; harness waits on SSE terminal events (no fixed sleeps), probes run until the burst completes |
| Reproduce | `python scripts/load_test.py --base-url http://127.0.0.1:8000 --concurrency 30,50 --runs 0 --work-seconds 0.25 --seed 42 --warmup 2 --output reports/local/load-matrix.json` against the compose stack (`docker compose -p agent-platform-m3 up -d --build`) |
| Raw data | `reports/local/load-matrix.json` (git-ignored local raw JSON: per-endpoint raw samples, config, outcomes, errors) |
| Commit | M3-T13 commit (measurement ran with the SSE drain fix in the working tree) |

## 1. Measured

Percentiles use nearest-rank on retained raw samples (`raw_samples_ms` in the raw JSON). Latencies
are client-observed HTTP request durations in milliseconds; queue wait is the `run.started` event
timestamp minus the run `created_at`; end-to-end is the terminal event timestamp minus
`created_at` (all server timestamps). All `POST /runs` created runs, all runs reached
`run.succeeded`, and the HTTP error rate is 0 (2,438 HTTP requests at concurrency 30; 3,316 at
concurrency 50, including SSE streams and probes).

| Metric | Concurrency 30 (30 runs) | Concurrency 50 (50 runs) | Target | Result |
|---|---:|---:|---|---|
| Burst wall duration | 9.875 s | 16.312 s | reported | recorded |
| Run throughput | 3.038 runs/s | 3.065 runs/s | reported | recorded |
| HTTP request rate (burst + SSE + probes) | 246.9 req/s | 203.3 req/s | reported | recorded |
| `POST /runs` p50 / p95 / p99 | 257.15 / **469.31** / 481.86 ms | 407.71 / **695.40** / 714.23 ms | p95 <= 150-200 ms | **missed** at both levels |
| `GET /runs` p50 / p95 / p99 | 7.33 / **16.26** / 37.26 ms (1,097 samples) | 7.86 / **26.16** / 48.45 ms (1,480 samples) | p95 <= 150-200 ms | met at both levels |
| `GET /runs/{id}` p50 / p95 / p99 | 6.20 / **13.61** / 29.47 ms (1,281 samples) | 6.76 / **23.27** / 38.70 ms (1,736 samples) | p95 <= 150-200 ms | met at both levels |
| Queue wait p50 / p95 | 4.551 / 8.841 s | 7.718 / 14.824 s | reported | recorded (single sequential worker) |
| End-to-end run p50 / p95 | 4.827 / 9.117 s | 7.994 / 15.100 s | reported | recorded (single sequential worker) |
| HTTP error rate / run outcomes | 0.0 / 30 succeeded | 0.0 / 50 succeeded | 0 unexpected errors | met |

Notes on measurement:

- One RQ worker processes jobs sequentially (each `work_seconds=0.25` run plus job/fork overhead);
  queue wait and end-to-end times therefore grow with the burst size. The p95 control-plane target
  applies to `GET`/`POST` API calls; `GET /runs` and `GET /runs/{id}` meet it, while `POST /runs`
  is **missed** under the burst because of the synchronous commit + enqueue/SSE setup path and
  host-to-Docker Desktop port forwarding (measured values recorded; no p95 claim of success).
- The first measurement run before the SSE fix dropped terminal events for 3/30 and 2/50 streams
  (`no terminal event`); the root cause was fixed (see Worse than expected / BUG-017) and the
  table above is the clean rerun after rebuilding the stack from the fixed code.
- Warm-up: 2 sequential runs before the concurrency levels; no artificial sleep-based wait is used
  by the harness (each run task streams SSE until the terminal event; probe start/stop uses
  `asyncio.Event` and back-to-back requests).

## 2. Worse than expected

- **`POST /runs` p95 missed the <= 150-200 ms target** at both 30 (469 ms) and 50 (695 ms)
  concurrent bursts. The harness sends 30/50 simultaneous POSTs and generates 203-247 HTTP
  requests/s including back-to-back probe loops; the API is a single Uvicorn process running
  FastAPI threadpool handlers in a Docker Desktop WSL2 VM with no CPU/RAM limits recorded.
- **SSE terminal-event race found by the load harness (BUG-017):** when the worker committed a
  terminal status between the stream's event fetch and its `get_run` status check, the stream
  returned without yielding the terminal event. Fixed in `api/events.py` by re-entering the fetch
  loop once when the run is terminal (draining any persisted terminal event) before closing; a
  deterministic unit regression test (`test_stream_drains_terminal_event_when_run_becomes_terminal_between_fetch_and_check`)
  reproduces the race, and the clean rerun produced 30/30 and 50/50 `run.succeeded`.
- **Queue wait and e2e are worker-bound** in this setup: one sequential RQ worker plus 0.25 s
  fixture work gives p95 queue wait 8.84 s / 14.82 s and p95 e2e 9.12 s / 15.10 s; this is a
  measurement of the single-worker compose profile, not a claim about horizontally scaled
  workers.

## 3. Decision

Accept the measured numbers as the M3 load baseline and record the `POST /runs` p95 target as
**missed** rather than changing the target after the fact. The design's "measured value replaces
target" applies to future tuning (e.g. reducing synchronous work per POST, keep-alive/HTTP
pipelining, or scaling API workers) and is tracked for M6 operational work. The SSE terminal
drain fix is kept as a correctness fix (no API contract change). Load harness remains a script,
not part of PR CI; raw JSON is retained locally under `reports/local/load-matrix.json`.

## 4. Next

1. M3-T14 — seed 100k events and benchmark event/history queries with `EXPLAIN ANALYZE`;
   complete `reports/event_query.md`.
2. M3-T15..T17 — chaos scripts (worker kill, Redis restart, duplicate scheduler, DB outage),
   ADR 004/005/007 acceptance + Spec vs reality, M3 gate close.
3. M6 follow-up — re-run the load harness with explicit container CPU/RAM limits and multiple
   API/worker replicas to evaluate whether `POST /runs` p95 can meet the 150-200 ms target.

## 5. Limitations

This report measures one host (Windows 11 Pro load generator, Docker Desktop WSL2 VM, single API
process, single sequential RQ worker, no explicit compose limits) with a synthetic EchoRunner
fixture and back-to-back probe loops; it does not establish latency on production hardware,
multi-node clusters, real sandbox workloads, or fixed-RPS open-loop traffic. Percentiles are
derived from 30/50 POST samples and 1,097-1,736 GET samples per level; p99 for POST has only 30/50
samples. Raw JSON is git-ignored locally and was not committed; the numbers above are copied from
that file.

## 6. Gate checklist (from milestone doc)

- [x] 30-50 concurrent-run load report has p95, error rate, environment and limits — measured at
  concurrency 30 and 50 with environment line, no compose limits recorded, 0.0 HTTP error rate,
  30/30 and 50/50 succeeded outcomes, raw JSON under `reports/local/load-matrix.json`.
- [x] p95 target recorded as met or missed (measured value replaces target) — `GET /runs` and
  `GET /runs/{id}` met <=150-200 ms (p95 16.3-26.2 ms / 13.6-23.3 ms); `POST /runs` missed
  (p95 469.3 ms at 30 and 695.4 ms at 50) and is recorded as missed.
