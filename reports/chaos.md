# chaos

| Field | Value |
|---|---|
| Report | `chaos` |
| Milestone | M3 — Triggers, Observability and Crash Recovery |
| Status | in progress — worker kill + zombie immunity measured (M3-T15); Redis restart, duplicate scheduler and DB outage readiness pending (M3-T16) |
| Date | 2026-12-20 |
| Question | How long is recovery after worker kill; do zombie/Redis/duplicate-scheduler cases behave as designed? |
| Design | [docs/design/003-scheduler-observability-recovery.md](../docs/design/003-scheduler-observability-recovery.md), [docs/milestones/M3-scheduler-observability-recovery.md](../docs/milestones/M3-scheduler-observability-recovery.md) |
| Environment | Host Windows 11 Pro (i5-13400F, 16 logical CPUs, 31.8 GiB RAM); Docker Desktop 4.103.0 WSL2 VM 16 vCPU / 15.54 GiB; compose project `agent-platform-m3` on a fresh stack (`down -v` then `up -d --scale worker=2`): 1 API uvicorn container, 2 RQ worker containers (each runs cron scheduler thread + reaper thread + short-TTL RetryScheduler thread), PostgreSQL 16-alpine, Redis 7-alpine; **no container CPU/RAM limits set**; `work_seconds=10`, run timeout 120 s, `max_attempts=3`; lease TTL 30 s + reaper grace 10 s + retry backoff 1 s; RetryScheduler tick 1 s + lock TTL 5 s; recovery target 60 s |
| Reproduce | `docker compose -p agent-platform-m3 up -d --scale worker=2` (fresh stack: `down -v` first); then `python scripts/chaos_worker.py --project agent-platform-m3 --base-url http://127.0.0.1:8000 --work-seconds 10 --timeout-seconds 120 --recovery-target-seconds 60 --scenario both --output reports/local/chaos-worker.json` (Docker CLI must be on `PATH`). The script starts a long EchoRunner run, finds the worker container processing it from RQ logs, and either kills it (`docker kill`) or freezes it (`docker pause`), polls `/runs/{id}` + `/runs/{id}/events`, asserts guards, and writes raw JSON; for worker kill the container is restarted in the cleanup block. |
| Raw data | `reports/local/chaos-worker.json` (git-ignored local raw JSON: per-scenario kill/freeze epochs, requeue event, event lists before/after thaw, stale guard log line, checks, environment note) |
| Commit | M3-T15 commit (RetryScheduler lock failover + `ceil_schedule_time` fix + chaos harness measured in working tree) |

## 1. Measured

### 1.1 Worker kill mid-run (`worker_kill`)

Raw JSON fields: `run_id=2a2733c3-5c11-4737-a1ef-a19f2f997575`,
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

### 1.2 Zombie writer freeze (`zombie_freeze`)

Raw JSON fields: `run_id=a8df5133-d72a-4078-a494-cf7d7e61afc5`,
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

### 1.3 Recovery formula observed

`lease_expires_at` is refreshed every `HEARTBEAT_SECONDS=5` to `now + 30 s`; after a kill/freeze the
last heartbeat's 30 s lease expires, the reaper waits `REAPER_GRACE_SECONDS=10` and requeues with
`backoff(attempt 1) = 1 s` (`RUN_RETRY_BASE_SECONDS=1`). Measured kill → recovery 40.565 s ≈ 30 s
lease + 10 s grace + reaper tick; recovery → attempt 2 start 1.95 s ≈ 1 s backoff + ceiling of RQ's
integer-second scheduled timestamp + 1 s RetryScheduler tick; attempt 2 duration ≈ 10.35 s for
`work_seconds=10`.

## 2. Worse than expected

Two real defects surfaced while running the worker-kill chaos scenario and were fixed in M3-T15:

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

Both fixes were validated by the clean two-scenario chaos run recorded in raw JSON; no other
scenario exceeded its target in M3-T15. Note that the retry backoff now takes effect at the next
whole second (at most <1 s additional delay), which is acceptable for retry scheduling and required
to avoid the lost-wakeup edge.

## 3. Decision

- Worker-kill recovery is **demonstrated** with raw timings: kill epoch → `run.recovered` 40.565 s
  (< 60 s target), → attempt 2 start 42.517 s, → terminal success 52.862 s; the run was not stuck
  and attempt fencing held (BUG-018/BUG-019 fixes included).
- Zombie immunity is **asserted**: frozen worker paused until attempt 2 succeeded, then thawed;
  heartbeat and completion guards both rejected (`stale_worker_rejected`, zero rows changed), events
  before/after thaw identical, single terminal `run.succeeded` attempt 2.
- RetryScheduler failover bound is lock TTL 5 s + tick 1 s; both kill and freeze runs exercised
  ownership handover while the victim was dead/frozen.

## 4. Next

1. M3-T16 — measure and document the remaining chaos scenarios on the same stack: Redis restart
   (queued runs not lost), duplicate scheduler (two scheduler instances → one run per slot), DB
   outage readiness (`/health/ready` 503), and poison-run attempt limit; append results/expected vs
   actual to this report and close it (reports 8/15).
2. M3-T17 — ADR 004/005/007 acceptance + Spec vs reality; complete M3 gate checklist with links to
   reports/tests; hand-off to M4.

## 5. Limitations

This is a single-host Docker Desktop WSL2 measured run (1 API, 2 workers, 1 PostgreSQL, 1 Redis;
no container CPU/RAM limits) with one sample per T15 scenario, not a statistical distribution or a
production multi-node claim. Kill is `docker kill` (container exits; not a power loss of the host),
and the zombie is simulated with `docker pause` (SIGSTOP-like freeze), not an arbitrary network
partition or disk-hung process. The chaos harness is separate from CI correctness tests (wall-clock
polling and Docker control); correctness determinism remains in the injection/clock tests. Raw JSON
from the two initial failed runs that exposed BUG-018/BUG-019 was overwritten by the clean rerun;
those failure observations are recorded from the local logs and the fixes are covered by committed
unit/integration tests. Worker containers share the compose `WORKER_ID=worker-compose-1` env value,
so `worker_id` in logs is not unique per replica (attempt tokens, not worker ids, provide fencing).
