# policy_adversarial

| Field | Value |
|---|---|
| Milestone | M4 |
| Status | not started |
| Question | Does every adversarial row behave as specified (expected vs actual)? |
| Design | see docs/milestones/M4-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M4 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- Expected vs actual outcome for every row of the design-004 adversarial matrix
- Policy decision latency p50/p95 (decision step, no provider call)
- Fail-closed proof: policy-service error denies privileged action (fault injection)
- Approval lifecycle: one-time, expiry, stale attempt, replay, conflicting decisions
- Real search_policy + query_sql through gateway with limits, audited
- Prompt-injection via real search_policy output: no policy change, no follow-on action
- Redacted audit sample: actor/run/attempt/tool/version/decision/reason; no secrets

## Gate checklist (from milestone doc)

- [ ] schema/registration/policy/order tests pass incl. fail-closed
- [ ] actual RAG read-only tools execute through gateway with enforced bounds
- [ ] approval blocks and resumes correctly incl. stale/expired/replayed
- [ ] complete adversarial matrix has expected/actual outcomes
- [ ] audit sample useful without secrets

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
