# release_review

| Field | Value |
|---|---|
| Milestone | M6 |
| Status | not started |
| Question | Threat review, rollback drill, known limitations, release notes evidence |
| Design | see docs/milestones/M6-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M6 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Threat review: every TH-01..TH-28 row has status in mitigated(test)/mitigated(design)/accepted(reason)/out of scope with evidence link
- Rollback drill: timestamped before/after state (image tags, readiness, run/event counts unchanged)
- Every ADR accepted/superseded with consequences + revisit triggers; every design has measured Spec vs reality
- Known limitations list (README), release notes wording not production-ready, demo link, tag v0.1.0

## Gate checklist (from milestone doc)

- [ ] clean-start instructions reproducible; all evidence linked
- [ ] runbook commands exercised; rollback/drain actually exercised
- [ ] README lists limitations and does not imply unsupported scale/accuracy/deployment
- [ ] demo shows one real run, failure/recovery, policy denial, version diff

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
