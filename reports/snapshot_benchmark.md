# snapshot_benchmark

| Field | Value |
|---|---|
| Milestone | M2 |
| Status | not started |
| Question | Is content-addressed snapshot/restore faster than copy/tar on 20k-50k files, and where is it not? |
| Design | see docs/milestones/M2-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M2 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Dataset spec: file counts 500/20k/50k, size distribution, dupes 0/30/70%, seed, nesting, Unicode names
- Baselines: naive copy and tar; candidates: dedup, dedup+parallel, incremental, packing (only if profiled)
- Methods table: p50/p95 across >=5 repetitions after 1 warm-up; bytes stored/read; peak RSS; CPU time
- Cache state (cold/warm) and hardware line; randomised order; same dataset copies
- cProfile + py-spy output naming hot functions and their share; what the optimisation targets
- Workloads where the chosen method is NOT faster; raw JSON path under reports/local/

## Gate checklist (from milestone doc)

- [ ] reports/m2-environment.md recorded before benchmark work
- [ ] >= 20,000 files in the full benchmark; raw data retained
- [ ] copy and tar baselines compared fairly (same data, cache conditions, hardware)
- [ ] profiling points to optimised hot path; no intuition-only optimisation
- [ ] conclusion includes workloads where the selected approach is not better
- [ ] manifest determinism / restore hash-equivalence verified before timing counts

## Measured

_not started_

## Worse than expected

_not started_

## Decision

_not started_

## Next

_not started_

## Limitations

This report does not establish anything until it is complete.
