# chaos

| Field | Value |
|---|---|
| Report | `chaos` |
| Milestone | M3 — Triggers, Observability and Crash Recovery |
| Status | complete — M3-T15 (worker kill, zombie immunity) + M3-T16 (Redis restart, duplicate scheduler, DB outage readiness, poison run attempt limit) |
| Date | 2026-12-20 |
| Question | How long is recovery after worker kill; do zombie/Redis/duplicate-scheduler cases behave as designed? |
| Design | [docs/design/003-scheduler-observability-recovery.md](../docs/design/003-scheduler-observability-recovery.md), [docs/milestones/M3-scheduler-observability-recovery.md](../docs/milestones/M3-scheduler-observability-recovery.md) |
| Environment | Host Windows 11 Pro (i5-13400F, 16 logical CPUs, 31.8 GiB RAM); Docker Desktop 4.103.0 WSL2 VM 16 vCPU / 15.54 GiB; compose project `agent-platform-m3` fresh stack per scenario group (`down -v` then `up -d --scale worker=2`): 1 API uvicorn container, 2 RQ worker containers (each runs cron scheduler + reaper + short-TTL RetryScheduler; T16 worker image also runs reconciler), PostgreSQL 16-alpine, Redis 7-alpine; **no container CPU/RAM limits set**; T15: `work_seconds=10`, run timeout 120 s, `max_attempts=3`, lease TTL 30 s + reaper grace 10 s + retry backoff 1 s, RetryScheduler tick 1 s + lock TTL 5 s, recovery target 60 s; T16: `RECONCILE_TICK_SECONDS=5`, `RECONCILE_AGE_SECONDS=30`, 4 queued runs in the Redis-restart scenario, poison `max_attempts=2` / `work_seconds=30` |
| Reproduce | T15: `docker compose -p agent-platform-m3 up -d --scale worker=2` (fresh stack: `down -v` first), then `python scripts/chaos_worker.py --project agent-platform-m3 --base-url http://127.0.0.1:8000 --work-seconds 10 --timeout-seconds 120 --recovery-target-seconds 60 --scenario both --output reports/local/chaos-worker.json`. T16: `python scripts/chaos_resilience.py --project agent-platform-m3 --base-url http://127.0.0.1:8000 --queued-runs 4 --reconcile-timeout-seconds 120 --poison-timeout-seconds 120 --scenario all --output reports/local/chaos-resilience.json`. Docker CLI must be on `PATH`; both harnesses control containers with `docker kill`/`pause`/`stop`/`start` and restore them in `finally`. |
| Raw data | `reports/local/chaos-worker.json` (T15 raw JSON: kill/freeze epochs, requeue events, event lists, stale guard log, checks) and `reports/local/chaos-resilience.json` (T16 raw JSON: Redis queue lengths before/after restart, readiness probes, schedule/run/events, DB outage probes, poison attempts/events, checks); both git-ignored |
| Commit | M3-T15 + M3-T16 commits (T15 chaos harness + RetryScheduler/ceil fixes; T16 reconciler + resilience chaos harness measured in working tree) |

## 1. Measured

### 1.1 Worker kill mid-run (`worker_kill`, M3-T15)

Raw JSON: `reports/local/chaos-worker.json`, `run_id=2a2733c3-5c11-4737-a1ef-a19f2f997575`,
`target_worker_container=agent-platform-m3-worker-1`, `killed_container_status=exited`,
`post_kill_run={"status": "running", "attempt": 1}`. All six checks passed.

| Event | UTC timestamp | Offset from kill (s) | Evidence |
|---|---|---:|---|
| Run created / queued | 2026-12-20T12:25:13.648534Z | −0.320 | events seq 1–2 |
| Attempt 1 started on worker-1 | 2026-12-20T12:25:13.693071Z | −0.275 | event seq 3 (`run.started`, attempt 1) |
| **Kill epoch** (`docker kill worker-1`) | 2026-12-20T12:25:13.968334Z | 0.000 | `kill_epoch_ms=1797769513968.334` |
| Surviving worker-2 acquires RetryScheduler lock | 2026-12-20T12:25:18.421899Z | +4.454 | worker-2 log `retry_scheduler_lock_acquired` |
| **`run.recovered` emitted by reaper** | 2026-12-20T12:25:54.532848Z | **+40.565** | event seq 4, `attempt=1`, `code=lease_expired`, to `queued` |
| `run.retry_scheduled` | 2026-12-20T12:25:54.532848Z | +40.565 | event seq 5, `code=lease_expired` |
| Attempt 2 started on worker-2 | 2026-12-20T12:25:56.485073Z | +42.517 | event seq 6 (`run.started`, attempt 2) |
| Terminal `run.succeeded` (attempt 2) | 2026-12-20T12:26:06.830191Z | +52.862 | event seq 7; final run `status=succeeded`, `attempt=2` |

- Recovery detection (kill → `run.recovered`) = **40.565 s**, target `< 60 s` **met**. The timing is
  consistent with lease TTL 30 s + reaper grace 10 s plus tick granularity (the killed worker's last
  heartbeat extended the lease ~0.5 s before the kill).
- The killed worker-1 was the current RetryScheduler lock owner; surviving worker-2 took over the
  delayed-retry lock **4.454 s after the kill** (5 s lock TTL + 1 s tick), so the 1 s retry backoff
  job was enqueued by worker-2 and processed as attempt 2.
- Ordered events from the API: `run.created` (attempt 0) → `run.queued` (0) → `run.started` (1) →
  `run.recovered` (1, `lease_expired`) → `run.retry_scheduled` (1, `lease_expired`) →
  `run.started` (2) → `run.succeeded` (2). No terminal event for attempt 1.

### 1.2 Zombie writer freeze (`zombie_freeze`, M3-T15)

Raw JSON: `reports/local/chaos-worker.json`, `run_id=a8df5133-d72a-4078-a494-cf7d7e61afc5`,
`target_worker_container=agent-platform-m3-worker-2`, `paused_container_status=paused`. All ten
checks passed.

| Event | UTC timestamp | Offset from freeze (s) | Evidence |
|---|---|---:|---|
| Run created / queued | 2026-12-20T12:26:07.230494Z | −0.309 | events seq 1–2 |
| Attempt 1 started on worker-2 | 2026-12-20T12:26:07.265189Z | −0.274 | event seq 3 (`run.started`, attempt 1) |
| **Freeze epoch** (`docker pause worker-2`) | 2026-12-20T12:26:07.539011Z | 0.000 | `freeze_epoch_ms=1797769567539.011` |
| Worker-1 acquires RetryScheduler lock | 2026-12-20T12:26:12.804777Z | +5.266 | worker-1 log `retry_scheduler_lock_acquired` |
| **`run.recovered` emitted by reaper** | 2026-12-20T12:26:47.889354Z | **+40.350** | event seq 4, `attempt=1`, `code=lease_expired`, to `queued` |
| `run.retry_scheduled` | 2026-12-20T12:26:47.889354Z | +40.350 | event seq 5, `code=lease_expired` |
| Attempt 2 started on worker-1 | 2026-12-20T12:26:49.868667Z | +42.330 | event seq 6 (`run.started`, attempt 2) |
| Terminal `run.succeeded` (attempt 2) | 2026-12-20T12:27:00.215932Z | +52.677 | event seq 7; final run `status=succeeded`, `attempt=2` |
| Thaw epoch (`docker unpause worker-2`) | 2026-12-20T12:27:00.329Z | +52.790 | `thaw_epoch_ms=1797769620328.646` |
| Zombie logs lock lost | 2026-12-20T12:27:00.367490Z | +52.828 | worker-2 log `retry_scheduler_lock_lost` |
| Zombie stale heartbeat rejected | 2026-12-20T12:27:00.368773Z | +52.830 | worker-2 log `event=stale_worker_rejected`, `attempt=1`, `stage=heartbeat` |
| Zombie stale success rejected | 2026-12-20T12:27:10.401501Z | +62.862 | worker-2 log `event=stale_worker_rejected`, `attempt=1`, `stage=complete_success` |

- Recovery detection (freeze → `run.recovered`) = **40.350 s**, target `< 60 s` **met**. The paused
  worker-2 was also the RetryScheduler lock owner when frozen; worker-1 acquired the lock
  **5.266 s after the freeze** (5 s TTL + tick), scheduled the retry, and ran attempt 2 while the
  zombie was still paused. On thaw, worker-2 logged `retry_scheduler_lock_lost` and both guarded
  writes (`heartbeat` and `complete_success`) were rejected as stale; the zombie's RQ job then
  "completed" without writing a terminal event.
- Events before thaw and after thaw are **identical** (seq 1–7 above); `immunity_before_thaw` and
  `immunity_after_thaw` both report `ok=true`, `started_attempts=[1, 2]`, `terminal_events=[{type:
  run.succeeded, attempt: 2}]`; `terminal_before_thaw` was already `succeeded` attempt 2. The
  final run stayed `succeeded` attempt 2 after the zombie finished.
- The zombie stale log line captured in raw JSON:
  `{"ts":"2026-12-20T12:27:00.368773Z","level":"warning","component":"worker","event":"stale_worker_rejected","run_id":"a8df5133-d72a-4078-a494-cf7d7e61afc5","attempt":1,"msg":"stale_worker_rejected run_id=a8df5133-d72a-4078-a494-cf7d7e61afc5 attempt=1 worker_id=worker-compose-1 stage=heartbeat","worker_id":"worker-compose-1","stage":"heartbeat"}`.
- Both checks `events_unchanged_after_thaw=true` and `no_terminal_after_zombie_finish=true`
  confirm the attempt-token fence; no second terminal event or overwrite was written.

### 1.3 Recovery formula observed (M3-T15)

`lease_expires_at` is refreshed every `HEARTBEAT_SECONDS=5` to `now + 30 s`; after a kill/freeze the
last heartbeat's 30 s lease expires, the reaper waits `REAPER_GRACE_SECONDS=10` and requeues with
`backoff(attempt 1) = 1 s` (`RUN_RETRY_BASE_SECONDS=1`). Measured kill → recovery 40.565 s ≈ 30 s
lease + 10 s grace + reaper tick; recovery → attempt 2 start 1.95 s ≈ 1 s backoff + ceiling of RQ's
integer-second scheduled timestamp + 1 s RetryScheduler tick; attempt 2 duration ≈ 10.35 s for
`work_seconds=10`.

### 1.4 Redis restart with queued runs (`redis_restart`, M3-T16)

Raw JSON: `reports/local/chaos-resilience.json`. Fresh stack with `RECONCILE_ENABLED=true` on both
worker containers (`reconciler enabled=True tick_seconds=5.0 age_seconds=30.0`), `RECONCILE_AGE_SECONDS=30`.
Scenario: stop both workers so four new runs accumulate as Redis queue jobs (`docker stop --time 5`
states `exited`), crash-style `docker kill` the Redis container + `docker start` it (no graceful
save), restart both workers, and let the reconciler find queued runs with no live job.

| Step | UTC timestamp / value | Evidence |
|---|---|---|
| 4 runs created + queued while workers stopped | 12:49:03.028040Z – 12:49:03.189995Z | run ids `5ba144f0…`, `470b95c9…`, `bd5bd9e2…`, `2287d5a2…`; all `status=queued` |
| Redis queue before crash | `LLEN rq:queue:runs = 4`, `ZCARD rq:scheduled:runs = 0` | raw JSON `queue_len_before_kill=4` |
| **Redis kill** (`docker kill`, crash-style) | 12:49:03.366717Z | `redis_kill.returncode=0` |
| Readiness degraded during outage | 12:49:07.576614Z, HTTP **503**, `{"status":"degraded","checks":{"database":"ok","queue":"error"}}`, probe latency 3972.6 ms | detected ~4.21 s after kill |
| Liveness during outage | 12:49:07.578182Z, HTTP **200** `{"status":"ok"}`, latency 1.72 ms | `/health/live` stays ok |
| **Redis start** (`docker start`) + readiness recovered | start 12:49:07.578182Z; ready HTTP 200 at 12:49:07.756704Z (3.98 ms) | body `database=ok, queue=ok` |
| Queue after Redis restart (before workers start) | `LLEN rq:queue:runs = 0`, `ZCARD rq:scheduled:runs = 0` | **all 4 queue jobs lost** on crash restart |
| Workers started | 12:49:07.910309Z | both container states `running` |
| Reconciler logs 4 requeues | 12:49:33.836666Z – 12:49:33.847306Z, cutoff `12:49:03.832588Z` | 4 `reconciler_requeued_lost_run` JSON records, one per run id |
| Attempt 1 starts | 12:49:33.870275Z – 12:49:34.138095Z | all 4 runs `run.started` attempt 1 |
| All 4 runs `run.succeeded` attempt 1 | 12:49:34.095114Z – 12:49:34.361543Z | each run: created → queued → started → succeeded (4 events), no duplicate attempt |
| Time from workers start to all terminal | **26.451 s** (from Redis start **26.783 s**) | raw JSON timer fields |
| Reconciler logged each run id | 4/4 run ids present | `reconcile_logs` parse of worker container logs |

All 11 checks passed (`ready_before_restart`, `workers_stopped_before_restart`,
`runs_queued_before_restart`, `queue_had_jobs_before_restart`, `readiness_degraded_during_outage`,
`live_ok_during_outage`, `readiness_recovered_after_restart`, `queue_jobs_lost_on_restart`,
`workers_running_after_start`, `all_runs_succeeded_attempt_1_once`,
`reconciler_logged_each_run`). No run was lost: PostgreSQL retained 4 `queued` runs while Redis was
empty, the reconciler re-enqueued each once after the 30 s age threshold (first requeue at ~25.9 s
after worker start / ~30.8 s after creation; cutoff was `created_at + 30 s`), and each ran exactly
once with attempt 1.

**New product code exercised (M3-T16):** `service/reconciler.py` (`Reconciler.tick` scans
`list_queued_before(now - RECONCILE_AGE_SECONDS)`, asks `RQQueue.pending_run_ids()` for run ids
currently waiting in the RQ queue or scheduled registry — deliberately excluding started jobs so a
stale zombie job cannot mask a lost retry — and re-enqueues missing queued runs; each tick is
idempotent/safe under at-least-once claim fencing), SQL and in-memory `list_queued_before`, worker
entrypoint reconciler flag/thread behind `RECONCILE_ENABLED` (compose `true`, default `false`);
unit tests `tests/unit/test_reconciler.py`, `tests/integration/test_redis_rq.py::test_reconciler_requeues_lost_queued_runs_after_redis_flush`.

### 1.5 Duplicate scheduler (`duplicate_scheduler`, M3-T16)

Raw JSON: `reports/local/chaos-resilience.json`. Two worker containers run the cron scheduler
thread (`SCHEDULER_ENABLED=true` in compose); both captured `scheduler enabled=True` flags in their
container logs. A schedule with cron `* * * * *` (UTC) was created at 12:49:35.180361Z with
`next_run_at=2026-12-20T12:50:00Z`; the harness waited for the natural minute slot and polled the
API for runs with that `schedule_id`.

| Observation | Value |
|---|---|
| Worker containers with scheduler enabled | 2 / 2 (`worker-1`, `worker-2` scheduler flags present) |
| Schedule created | id `86648594-397b-4e56-978e-4c0b14f9208b`, cron `* * * * *`, timezone UTC, next_run_at 12:50:00Z |
| First (and only) cron run seen | run `e1788155-a8c2-4137-b462-7480d39bb36e`, created 12:50:00.161247Z, **+200.742 ms** after the scheduled slot |
| Runs for this schedule after 3 s grace | **1** (no extra/duplicate run) |
| Run trigger fields | `trigger_type=cron`, `schedule_id=86648594-…`, `trigger_key=8ad0b98703f610b2416b69933260cb17ef2f92d99b66a6de89706cb6a8312fbf` |
| Run outcome | `status=succeeded`, `attempt=1`, started 12:50:00.215392Z, finished 12:50:00.439086Z |
| Events | 4 ordered events: created, queued, started (attempt 1), succeeded (attempt 1) |
| Schedule cleanup | `PATCH /schedules/{id} {"enabled": false}` → 200 |

All 7 checks passed (`two_scheduler_workers_enabled`, `schedule_created`, `one_run_for_slot`,
`cron_trigger_fields`, `succeeded_attempt_1`, `single_started_and_succeeded_event`,
`no_extra_run_after_grace`). Exactly one cron run was created for the slot with two scheduler
instances ticking; `scheduler_run_verdict.ok=true`.

### 1.6 Database outage readiness (`db_outage`, M3-T16)

Raw JSON: `reports/local/chaos-resilience.json`.

| Step | UTC timestamp / value | Evidence |
|---|---|---|
| Readiness before outage | 12:50:03.772149Z, HTTP **200**, body `database=ok, queue=ok`, latency 3.24 ms | health_before |
| **PostgreSQL stop** (`docker stop --time 5 postgres`) | 12:50:03.812627Z, returncode 0, container state `exited` | stop |
| Readiness degraded | 12:50:08.112155Z, HTTP **503**, body `{"status":"degraded","checks":{"database":"error","queue":"ok"}}`, probe latency 3952.1 ms | **4.30 s** detection from stop |
| Liveness during outage | 12:50:08.113727Z, HTTP **200** `{"status":"ok"}`, latency 1.78 ms | live stays ok while DB down |
| API/worker containers during outage | API `running`; worker-1/worker-2 `running` | no container exited/crashed on DB loss |
| **PostgreSQL start** + readiness recovered | start 12:50:08.227141Z; ready HTTP **200** at 12:50:08.671452Z (body `database=ok, queue=ok`, latency 13.73 ms) | recovery **0.444 s** |
| PostgreSQL health after restart | `healthy` | container healthcheck |
| New run after recovery | `af651e3c-d62f-40b0-85e8-574206e11e47` created 12:50:11.696057Z, `status=succeeded`, `attempt=1`, events created → queued → started → succeeded | run_after_recovery_succeeds |
| All containers after | API/Postgres/Redis/worker-1/worker-2 `running` | containers_running_after |

All 8 checks passed. The readiness probe returned a typed 503 with `database=error` while
`/health/live` stayed 200 and containers stayed running; after restarting PostgreSQL, readiness
returned 200 and the next run succeeded normally. Detection took ~4.3 s because the failing
readiness check waits on the dependency connection attempt (see §2/§5).

### 1.7 Poison run attempt limit (`poison`, M3-T16)

Raw JSON: `reports/local/chaos-resilience.json`, run `c31e7104-62a3-4a8f-a646-8198ca3bda73`,
`max_attempts=2`, `work_seconds=30`, timeout 120 s. Both workers were deliberately killed on
successive attempts; the first killed container was restarted to perform the final reap while the
second remained exited.

| Event | UTC timestamp | Evidence |
|---|---|---|
| Run created / queued | 12:50:12.541818Z | events seq 1–2 |
| Attempt 1 started on worker-1 | 12:50:12.578279Z | event seq 3 (`run.started`, attempt 1) |
| **Kill 1** (`docker kill worker-1`) | 12:50:12.849443Z | worker-1 `exited`, returncode 0 |
| `run.recovered` + `run.retry_scheduled` attempt 1 | 12:50:53.217174Z | events seq 4–5, `code=lease_expired`, to `queued` |
| Attempt 2 started on worker-2 | 12:50:55.106897Z | event seq 6; **+42.257 s** after kill 1 (run status `running` when observed) |
| **Kill 2** (`docker kill worker-2`) | 12:50:55.134725Z | worker-2 `exited`, returncode 0 |
| Worker-1 restarted for final reap | 12:50:55.392871Z | container `running` |
| `run.recovered` attempt 2 + terminal `run.failed` | 12:51:35.316690Z | events seq 7–8, `attempt=2`, `code=lease_expired` |
| Final run | `status=failed`, `attempt=2`, `error_code=lease_expired`, finished 12:51:35.316690Z | ~39.9 s after worker-1 restart; attempt limit reached |

All 8 checks passed (`attempt1_killed`, `attempt1_recovered_lease_expired`, `attempt2_started`,
`attempt2_killed`, `attempt_limit_enforced`, `no_attempt_beyond_limit`, `recovery_bounded_to_attempts`,
`single_terminal_failed_event`). Events: 8 total — created, queued, started (1), recovered (1,
`lease_expired`), retry_scheduled (1), started (2), recovered (2, `lease_expired`), failed (2,
`lease_expired`). `started_attempts=[1, 2]`, `recovered_attempts=[1, 2]`, one terminal
`run.failed` attempt 2, **no attempt 3**; `verdict.ok=true`. This complements the deterministic
PostgreSQL integration test `tests/integration/test_reaper_postgres.py::test_reaper_fails_exhausted_lease_on_postgres`
for the same policy (`attempt >= max_attempts` → failed `lease_expired`).

### 1.8 Expected vs actual (M3-T16 scenarios)

| Scenario | Expected | Actual | Verdict |
|---|---|---|---|
| Redis restart with queued runs | Redis loses queue jobs; PostgreSQL keeps queued runs; readiness reports queue error 503; after workers return the reconciler re-enqueues missing queued runs; no lost run; each runs once | Queue `4 → 0` jobs, 4 DB runs still `queued`; 503 body `queue=error`; Redis back/ready 200; reconciler logged 4 requeues at cutoff `12:49:03.833Z`; 4/4 `run.succeeded` attempt 1, single `run.started` each; workers start → all terminal **26.451 s** | **pass** (11/11 checks) |
| Duplicate scheduler | Two scheduler instances on same due slot → exactly one cron run | Both worker containers `scheduler enabled=True`; schedule `* * * * *` due `12:50:00Z`; one run created at `12:50:00.161Z` (+200.7 ms), `trigger_type=cron`, `trigger_key` present, succeeded attempt 1; 1 run after grace | **pass** (7/7 checks) |
| DB outage readiness | `/health/ready` 503 with database error; `/health/live` still 200; recovery to 200; API/workers stay up | Postgres stopped; first 503 at +4.30 s body `database=error,queue=ok`, live 200; containers running; Postgres restarted, ready 200 after 0.444 s, Postgres `healthy`; new run succeeded attempt 1 | **pass** (8/8 checks) |
| Poison run reaches attempt limit | Repeated worker loss bounded by `max_attempts`; final `failed lease_expired`; no further attempt | `max_attempts=2`: attempts 1, 2 started; kills on both; final `failed`, `attempt=2`, `error_code=lease_expired`; 8 events including recovered/failed on attempt 2; no attempt 3 | **pass** (8/8 checks) |

## 2. Worse than expected

Two real defects surfaced while running the T15 worker-kill chaos scenario and were fixed in
M3-T15; three environment/design observations from T16 are recorded rather than hidden:

1. **RQ's built-in scheduler lock had no failover (BUG-018).** `Worker.work(with_scheduler=True)`
   starts an RQ scheduler process only on the worker that wins `rq:scheduler-lock:runs` at startup;
   the losing worker never retries, and RQ's `acquire_locks` TTL is `interval + 60` (~61 s). In the
   first chaos attempt, killing the lock-owning worker left the reaped run at `status=queued`,
   `attempt=1` with only `run.recovered` + `run.retry_scheduled` for ~61 s until that container was
   restarted (the delayed retry job sat in `ScheduledJobRegistry` unscheduled). Fix: every worker now
   runs a lightweight `RetryScheduler` thread (`src/agent_platform/service/retry_scheduler.py`) that
   acquires/refreshes the same RQ lock each tick, immediately shortens its TTL to 5 s while checking
   ownership atomically, and only the owner calls `enqueue_scheduled_jobs()`; workers start with
   `with_scheduler=False`. Killing/freezing the lock owner now hands ownership to a survivor within
   ~5–6 s (measured +4.454 s after kill, +5.266 s after freeze). Evidence:
   `tests/integration/test_redis_rq.py::test_retry_scheduler_fails_over_after_short_lock_ttl_and_enqueues_due_job`,
   raw `reports/local/chaos-worker.json`, worker logs above.
2. **Delayed retry job could run before `available_at` and be skipped forever (BUG-019).** RQ's
   `ScheduledJobRegistry.schedule` stores integer epoch seconds (`utctimetuple` floors
   microseconds), while PostgreSQL `available_at` keeps microseconds. In a first full run after the
   RetryScheduler fix, the retry job became due up to 1 s early, a worker claimed it ~44 ms before
   `run.available_at`, `RunService.claim` returned `None` (not yet available), the RQ job was marked
   successful in 23 ms, and the run stayed `status=queued`, `attempt=1` with no live job (the
   subsequent chaos run timed out at 180 s). Fix: `RQQueue.enqueue` now schedules delayed jobs at
   `ceil_schedule_time(now, delay_seconds)` (rounded up to a whole UTC second) via `enqueue_at`, so
   the stored score is never earlier than the DB `available_at`. Evidence:
   `tests/unit/test_queue_schedule.py`, `tests/integration/test_redis_rq.py` (metadata delay 30 s
   and failover tests), and the clean re-run above with new runs after rebuilding the worker and
   resetting the stack.
3. **Readiness degradation is not instantaneous under abrupt dependency loss.** The first
   `/health/ready` probe after stopping PostgreSQL (or killing Redis) returned 503 only after
   ~4.2–4.3 s wall time (probe latency ~3.95 s) because the failing dependency check waits on its
   connection attempt/timeout. During that window an orchestrator polling faster could still see
   200. This is recorded as a measured limitation (a bounded connect timeout / cached health state
   would shorten it) rather than claimed as instant; once the probe returned, the typed body and
   recovery behaviour were correct.
4. **Redis restart required draining queued runs to Redis.** While workers are idle they sit in a
   Redis `BLPOP`; pausing a worker container still leaves its blocked connection registered, so
   Redis assigns new jobs to the frozen socket and `LLEN` does not show them (observed 2/4 in a
   paused-worker debug run). The harness therefore stops both workers while creating the 4 queued
   runs (all 4 visible as `LLEN=4`), crashes/restarts Redis, then starts the workers; this exercises
   the crash-loss reconciliation path deterministically.

## 3. Decision

- **Worker-kill recovery is demonstrated** with raw timings: kill epoch → `run.recovered` 40.565 s
  (< 60 s target), → attempt 2 start 42.517 s, → terminal success 52.862 s; the run was not stuck
  and attempt fencing held (BUG-018/BUG-019 fixes included).
- **Zombie immunity is asserted**: frozen worker paused until attempt 2 succeeded, then thawed;
  heartbeat and completion guards both rejected (`stale_worker_rejected`, zero rows changed), events
  before/after thaw identical, single terminal `run.succeeded` attempt 2.
- **Redis restart loses queue jobs but not runs**: PostgreSQL retained all 4 queued runs, the new
  `Reconciler` re-enqueued each once at the 30 s age cutoff, and all 4 succeeded attempt 1 with no
  lost or duplicate attempt. Reconciliation is idempotent under at-least-once queue delivery; claim
  fencing (one owner per attempt) is unchanged.
- **Duplicate scheduler creates one run per slot**: with two scheduler-equipped workers, the cron
  slot produced exactly one run (`trigger_type=cron`, deterministic `trigger_key`, attempt 1, one
  started/succeeded event). PostgreSQL advisory-lock serialization plus the unique `trigger_key`
  held.
- **Database outage readiness behaves as designed**: `/health/ready` 503 typed with
  `database=error`, `/health/live` 200, API/workers stayed running, readiness recovered in 0.444 s
  after Postgres start, and a new run succeeded. The ~4.3 s first-probe detection latency is
  recorded as a limitation.
- **Poison run stops at the attempt limit**: two consecutive worker deaths with `max_attempts=2`
  produced exactly two started/recovered attempts and one terminal `run.failed` (`lease_expired`)
  on attempt 2; no attempt 3.
- RetryScheduler failover bound is lock TTL 5 s + tick 1 s; both kill and freeze runs exercised
  ownership handover while the victim was dead/frozen.

## 4. Next

1. M3-T17 — accept ADR 004/005/007, fill Spec vs reality across design 003/ADRs (including the
   recorded honest limitations: POST `/runs` p95 missed; lease timestamps use injectable clock, not
   SQL `now()`; API-only `/metrics` scrape in compose; OTLP optional; `run.heartbeat` reserved with
   no event row; reconciliation age 30 s + tick rather than RQ job-id idempotence; readiness probe
   latency ~4 s), complete the reports index (8/15) and M3 gate checklist (8/8), and hand off to
   M4-T01.
2. M4-T01 — lock policy order, reason codes, approval states and budget enums after M3 gate close.

## 5. Limitations

This is a single-host Docker Desktop WSL2 measured run (1 API, 2 workers, 1 PostgreSQL, 1 Redis;
no container CPU/RAM limits) with one sample per scenario (T15 and T16), not a statistical
distribution or a production multi-node claim. Kill is `docker kill` (container exits; not host
power loss); the zombie is simulated with `docker pause` (SIGSTOP-like freeze), not an arbitrary
network partition or disk-hung process. The Redis restart scenario is crash-style (`docker kill` +
`docker start`, losing in-memory queue data) with workers stopped while runs are queued and started
afterwards; it exercises reconciler startup and the 30 s `RECONCILE_AGE_SECONDS` threshold, not a
graceful Redis shutdown or live-worker reconnection under queue loss. Reconciliation uses
`RECONCILE_TICK_SECONDS=5` + `RECONCILE_AGE_SECONDS=30` (first requeue ~30–35 s after a run becomes
queued) and does not use RQ job-id equality. The duplicate-scheduler scenario creates one schedule
and waits for a natural minute slot (fire delay measured +200.7 ms; one slot only). The DB outage
scenario stops/starts the PostgreSQL container (not a network partition or partial failure); first
readiness 503 detection took ~4.3 s because of the probe's dependency connection attempt. The poison
scenario uses `max_attempts=2`, `work_seconds=30` and two deliberate worker kills rather than a
natural poison agent. Chaos harnesses are separate from CI correctness tests (wall-clock polling and
Docker control); correctness determinism remains in the injection/clock tests. Raw JSON from the
initial failed runs that exposed BUG-018/BUG-019 was overwritten by clean reruns; those failure
observations are recorded from local logs and covered by committed unit/integration tests. Worker
containers share the compose `WORKER_ID=worker-compose-1` env value, so `worker_id` in logs is not
unique per replica (attempt tokens, not worker ids, provide fencing).
