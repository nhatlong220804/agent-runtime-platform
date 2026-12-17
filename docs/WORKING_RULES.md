# Working Rules

## Before each milestone

1. Read the milestone file and update its status only from evidence.
2. Write or revise the design interfaces and failure table before implementation.
3. Split work into small vertical tasks: contract, persistence, behavior, test, documentation.
4. Name the observable result of each task. Remove tasks with no test or measurement.
5. Record a non-goal when a requested addition belongs to a later milestone.

## While coding

- Keep the public run state machine explicit; do not infer status from incidental exception text.
- Use optimistic/guarded transitions; never blindly save a stale whole object.
- Validate API input at the boundary; trust internal typed contracts after that point.
- Keep infrastructure adapters replaceable for tests, but test real adapters in integration jobs.
- Errors use stable machine-readable codes and useful human details; do not leak secrets.
- Do not catch broad exceptions and silently continue.
- Do not add a comment narrating obvious code. Document non-obvious invariants in the design doc.
- Do not weaken a failing test to obtain green CI.

## Test discipline

- Write the failure case alongside the happy path, not as future cleanup.
- Unit tests use a controlled clock and in-memory adapters where this improves determinism.
- Integration tests must prove PostgreSQL/RQ behavior; SQLite alone cannot prove PostgreSQL
  locking, JSONB, or Redis recovery.
- Each bug gets a regression test and a one-sentence root cause in the milestone report.
- Avoid wall-clock sleeps in correctness tests. Load/recovery measurements may use real services.

## Design and ADR discipline

A design decision is incomplete unless it includes:

- the interface or schema affected;
- at least one rejected option and why;
- failure behavior and observability;
- rollout/rollback impact;
- a measurement that could reverse the decision.

After implementation, fill `Spec vs reality`. Do not rewrite history to make the initial design
look correct. This section is valuable interview evidence.

## Commit and PR discipline

- One behavioral change per commit; small commits take precedence over a heroic final push.
- Commit messages are concrete, lowercase after the prefix, and contain no emoji.
- Example: `test: cover retry after worker timeout`.
- Do not rewrite already-pushed history to look tidy.
- A PR includes: measured result, changes, known limitation/regression, next step.
- No push to a remote is assumed by the local completion checklist.

## Milestone gate

A milestone is complete only when:

- [ ] its documented API/behavior is implemented;
- [ ] normal and failure tests pass;
- [ ] real integration checks pass or are explicitly listed as unverified;
- [ ] the design and relevant ADRs are updated;
- [ ] its report lists results, surprises, decisions, and next actions;
- [ ] README claims are consistent with the evidence;
- [ ] the next milestone will not need to undo avoidable shortcuts.

## Stop conditions

Pause and reassess instead of adding code when:

- a state transition has more than one possible terminal writer;
- tests rely on timing sleeps that make them flaky;
- a new service is proposed without a concrete failure it solves;
- the report cannot explain the baseline or reproduce the result;
- the implementation hides a required boundary behind a mock in production.
