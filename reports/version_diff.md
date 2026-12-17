# version_diff

| Field | Value |
|---|---|
| Milestone | M5 |
| Status | not started |
| Question | Do two real RAG versions produce a paired, explainable diff (>=1 regression or honest negative)? |
| Design | see docs/milestones/M5-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M5 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Two version definitions (baseline vs deliberate change) and the expected direction stated before running
- Fixture set identity/hash, provenance (config hashes, concurrency, timeout, environment)
- Per-case paired outcomes/latency/cost and regression list with explanation codes; exclusions explicit
- Cheaper-but-worse check: answered counts both sides; unknown never zero
- Raw data path + reproduce command; paired counts and raw deltas (CIs only with justified method)

## Gate checklist (from milestone doc)

- [ ] immutable version/config provenance and fixture identity stored
- [ ] two actual versions execute in controlled conditions
- [ ] comparisons include per-case explanations and exclusions
- [ ] regression thresholds and missing-data behaviour unit tested
- [ ] report shows at least one found regression or honest negative result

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
