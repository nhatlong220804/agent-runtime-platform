# SLO and Alert Draft

**Status:** complete (M6-T07) — every row now cites measured values from a report or an
explicit `unmeasured` gap. Targets remain the pre-measurement values; misses are kept visible.
Do not present aspirational numbers as achieved, and do not treat these dev/CI-host numbers as
production guarantees.

Legend: `target` = desired before measurement; `measured` = actual from a report (environment
linked in the cell; numbers from different environments are not compared); `unmeasured` = no
evidence yet. Each report carries its environment line: host CPU/RAM/disk/filesystem, container
limits, worker count, workload definition, cache state (see each linked report, mostly
`reports/load_test.md`, `reports/chaos.md`, `reports/event_query.md`,
`reports/policy_adversarial.md`, `reports/model_cost.md`, `reports/snapshot_benchmark.md`).

| # | Signal | Definition | Target (pre-measurement) | Measured | Alert candidate | Alert rationale |
|---|---|---|---|---|---|---|
| S-01 | API availability / readiness | `/health/ready` true; dependency-inclusive (DB, queue) | healthy under normal operation | measured — compose stack 6/6 services healthy and kind 0 restarts ([reports/clean_start.md](../reports/clean_start.md), [reports/k8s_apply.md](../reports/k8s_apply.md)); DB outage drill: `/health/ready` 503 `database=error` while `/health/live` 200, recovered in 0.444 s + new run ok; Redis outage drill: ready 503 `queue=error`, live 200 ([reports/chaos.md](../reports/chaos.md); local Docker Desktop/WSL2, 1 worker unless scaling noted). Long-running multi-host availability unmeasured — single-host dev stack only | sustained readiness false (not a single probe) | dependency outage is the harmful condition |
| S-02 | Run dispatch correctness | zero runs reported succeeded without a terminal executor result | 0 false successes | measured — zombie/stale heartbeat `complete_success` rejected with events unchanged, single terminal event, poison stops at `max_attempts=2` ([reports/chaos.md](../reports/chaos.md)); nightly AOF Redis restart: all 4 queued runs succeeded attempt 1 exactly once, no duplicate `run.started`/`run.succeeded`; duplicate scheduler produced 1 cron run ([reports/heavy_ci.md](../reports/heavy_ci.md); GitHub Actions 4 vCPU runner). Production traffic unmeasured — no production deployment | any detected false terminal state | correctness harm, not utilisation |
| S-03 | Control-plane API p95 | p95 HTTP latency of `GET /runs`, `GET /runs/{id}`, `POST /runs` under documented load | <= 150-200 ms (M3 load environment) | measured — controlled host 30/50 concurrent ([reports/load_test.md](../reports/load_test.md); Windows 11/Docker Desktop/WSL2 16 vCPU, single worker): `GET /runs` p95 16.26/26.16 ms (met), `GET /runs/{id}` 13.61/23.27 ms (met), `POST /runs` p95 **469.31/695.40 ms (missed target)**. Composite GH runner nightly 30/50 ([reports/heavy_ci.md](../reports/heavy_ci.md); 4 vCPU shared runner): GET 11.83/14.82 ms, GET id 9.90/12.16 ms, POST 320.42/543.13 ms — informational only, not a gate | sustained breach under the documented load | user-visible control-plane degradation |
| S-04 | Queue wait | `started_at - created_at` p95; oldest queued age gauge | no unexplained age beyond workload target | measured — controlled host 30/50 concurrent, single worker: queue-wait p95 8.84/14.82 s, e2e run p95 9.12/15.10 s ([reports/load_test.md](../reports/load_test.md); 0.25 s work runs, 16 vCPU Docker VM). `oldest_queued_age_seconds` and `worker_inflight_runs` gauges exposed on `/metrics` (`../reports/m3-observability.md`). Sustained production queue age unmeasured — no long-running deployment | oldest queued age rising with workers idle or failed | queue backlog with idle/failed workers |
| S-05 | Recovery time | kill epoch → reaper requeue/fail epoch in the M3 chaos scenario | < 60 s target | measured — controlled host M3: worker kill recovery 40.565 s, zombie freeze 40.350 s ([reports/chaos.md](../reports/chaos.md)); nightly GH runner: worker kill 40.074 s, zombie freeze 40.43 s ([reports/heavy_ci.md](../reports/heavy_ci.md); 4 vCPU runner, compose 2 workers). DB outage readiness recovery 0.444 s; poison recovery bounded to attempts. | repeated recovery or stale attempts for the same run | recovery not converging |
| S-06 | Stale/poison runs | recovery count per run; attempts exhausted → failed | bounded by `max_attempts`; no stale loop | measured — poison `max_attempts=2`: attempt 1 killed → `run.recovered` `lease_expired` → attempt 2 killed → terminal `run.failed` `lease_expired`, no attempt 3; zombie stale `complete_success` rejected ([reports/chaos.md](../reports/chaos.md), [reports/heavy_ci.md](../reports/heavy_ci.md); local Docker Desktop and GH runner). M3 recorded poison `lease_expired` failed attempt 2. Production distributions unmeasured | same run recovered repeatedly; recovery stall | poison workload or worker crash pattern |
| S-07 | Tool/policy safety | unauthorised tool execution count (policy bypass) | 0 | measured in adversarial suite — 18/18 matrix rows pass, fail-closed 1/1, policy latency p50 0.0162 ms / p95 0.0200 ms, real prompt-injection `search_policy` output stayed data with follow-on `query_sql` denied ([reports/policy_adversarial.md](../reports/policy_adversarial.md); deterministic in-memory/PG tests, no LLM call). Production bypass telemetry unmeasured — no deployed production traffic | any bypass is critical | safety violation |
| S-08 | Cost accounting | per-run token/cost budget enforced or reported; unknown flagged | missing accounting = visibility failure | measured (deterministic fake provider) — pricing `v1` 8 scenarios: inside budget 60/20 cost 0.100000, 3 pre-check refusals with 0 provider calls, 2 post overruns cost 0.200000 with text withheld, missing/partial usage `tokens_unknown=true` cost NULL budget unchanged ([reports/model_cost.md](../reports/model_cost.md); no paid API call). Real-provider spend unmeasured — no paid provider in any milestone | budget overrun beyond policy; cost rows with `tokens_unknown` rising | uncontrolled spend or lost visibility |
| S-09 | Event query latency | p95 for paginated/events queries at the measured table size | < 200 ms at 100k events | measured — 5,000 runs / 100,000 events on local Docker Desktop PostgreSQL: all six HTTP scenarios p95 6.9-11.6 ms (met); deep offset 11.61 ms vs deep cursor 6.96 ms; EXPLAIN uses `ix_run_events_run_seq` and `ix_runs_status_lease_expires` ([reports/event_query.md](../reports/event_query.md); 16 vCPU Docker VM). Larger tables/long-running production unmeasured | sustained p95 breach | console/operator diagnostics degrade |
| S-10 | Snapshot restore correctness | hash-equivalent restore for every timed method/dataset | 100% (correctness gate, not an SLO) | measured — 100% byte-equivalent restores: M2 local benchmark 20k/50k x 0/30/70% duplicates with 5 timed reps/method, 30 verified restores per combo ([reports/snapshot_benchmark.md](../reports/snapshot_benchmark.md)); M6 nightly full matrix repeated 6/6 combos, 30 verified restores each ([reports/heavy_ci.md](../reports/heavy_ci.md); local Docker Desktop vs GH 4 vCPU Linux runner); sandbox workspace escaping symlink rejected ([reports/sandbox_security.md](../reports/sandbox_security.md)). All timed methods verified; no restore failure observed | any non-equivalent restore is a release blocker | data integrity |

## Summary of measured labels

- Measured and met: S-01 (drill readiness), S-02 (test/chaos), S-05 recovery < 60 s, S-06
  bounds, S-07 policy matrix, S-09 event query < 200 ms, S-10 restore correctness; S-03
  GET endpoints and S-04 queue-wait values recorded (no absolute queue target was set).
- Measured and **missed**: S-03 `POST /runs` p95 (469.31/695.40 ms vs <= 150-200 ms target) on
  the controlled M3 host; recorded under "Worse than expected" in `reports/load_test.md` and
  not hidden by target rewriting.
- Partially unmeasured: S-01 long-running multi-host availability, S-02 production traffic,
  S-04 sustained production queue age, S-07 production bypass telemetry, S-08 real-provider
  spend. These are called out explicitly rather than given aspirational numbers.
- S-10 is a correctness gate, not an SLO target; all observed restores were equivalent.

## Error budget / response style (small team, one host)

- No formal multi-window burn-rate policy. Instead: each alert names a **harm signal** and a bounded
  first response (see `RUNBOOK.md` section).
- Severity: correctness/security (S-02, S-07, S-10) are release blockers; availability/latency
  rows are investigated against the documented environment before any tuning.
- Targets are allowed to be missed in a report; the miss is recorded under "Worse than expected",
  not hidden by quietly rewriting the target.

## Environment for any measured value

Every measured cell in this table carries the environment/report link it came from: host
CPU/RAM/disk/filesystem, container limits, worker count, workload definition, cache state.
Numbers from different environments are not compared.
