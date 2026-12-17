# SLO and Alert Draft

**Status:** draft — targets are written before measurement and are explicitly labelled. In M6 every
row must either cite a measured value from a report or be marked `unmeasured`. Do not present
aspirational numbers as achieved.

Legend: `target` = desired before measurement; `measured` = actual from a report (fill in M6);
`unmeasured` = no evidence yet.

| # | Signal | Definition | Target (pre-measurement) | Measured | Alert candidate | Alert rationale |
|---|---|---|---|---|---|---|
| S-01 | API availability / readiness | `/health/ready` true; dependency-inclusive (DB, queue) | healthy under normal operation | unmeasured | sustained readiness false (not a single probe) | dependency outage is the harmful condition |
| S-02 | Run dispatch correctness | zero runs reported succeeded without a terminal executor result | 0 false successes | unmeasured | any detected false terminal state | correctness harm, not utilisation |
| S-03 | Control-plane API p95 | p95 HTTP latency of `GET /runs`, `GET /runs/{id}`, `POST /runs` under documented load | <= 150-200 ms (M3 load environment) | unmeasured | sustained breach under the documented load | user-visible control-plane degradation |
| S-04 | Queue wait | `started_at - created_at` p95; oldest queued age gauge | no unexplained age beyond workload target | unmeasured | oldest queued age rising with workers idle or failed | queue backlog with idle/failed workers |
| S-05 | Recovery time | kill epoch → reaper requeue/fail epoch in the M3 chaos scenario | < 60 s target | unmeasured | repeated recovery or stale attempts for the same run | recovery not converging |
| S-06 | Stale/poison runs | recovery count per run; attempts exhausted → failed | bounded by `max_attempts`; no stale loop | unmeasured | same run recovered repeatedly; recovery stall | poison workload or worker crash pattern |
| S-07 | Tool/policy safety | unauthorised tool execution count (policy bypass) | 0 | unmeasured | any bypass is critical | safety violation |
| S-08 | Cost accounting | per-run token/cost budget enforced or reported; unknown flagged | missing accounting = visibility failure | unmeasured | budget overrun beyond policy; cost rows with `tokens_unknown` rising | uncontrolled spend or lost visibility |
| S-09 | Event query latency | p95 for paginated/events queries at the measured table size | < 200 ms at 100k events | unmeasured | sustained p95 breach | console/operator diagnostics degrade |
| S-10 | Snapshot restore correctness | hash-equivalent restore for every timed method/dataset | 100% (correctness gate, not an SLO) | unmeasured | any non-equivalent restore is a release blocker | data integrity |

## Error budget / response style (small team, one host)

- No formal multi-window burn-rate policy. Instead: each alert names a **harm signal** and a bounded
  first response (see `RUNBOOK.md` section).
- Severity: correctness/security (S-02, S-07, S-10) are release blockers; availability/latency
  rows are investigated against the documented environment before any tuning.
- Targets are allowed to be missed in a report; the miss is recorded under "Worse than expected",
  not hidden by quietly rewriting the target.

## Environment for any measured value

Every measured cell in this table must carry (or link to) the environment line from its report:
host CPU/RAM/disk/filesystem, container limits, worker count, workload definition, cache state.
Numbers from different environments are not compared.
