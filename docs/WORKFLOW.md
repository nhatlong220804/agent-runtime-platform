# Workflow — How Work Gets Done in This Repository

This is the project-specific version of `projects/EXECUTION_PLAYBOOK.md`, aligned with
`WORKING_RULES.md`. It applies to every milestone M1-M6.

## 1. Session loop

```text
OPEN SESSION
  1. Read docs/STATUS.md → current focus + next three actions.
  2. Pick ONE task from docs/TASK_BOARD.md: top unblocked todo for the current milestone.
  3. Read its milestone row, relevant design doc section and ADR.
  4. Re-read the task's "Done when" — that sentence is the test you will satisfy.

DO THE WORK (TDD)
  5. Write the failing test for the behaviour or failure case first.
  6. Make it pass with the smallest honest change; keep the M1-M4 invariants intact.
  7. If the design is wrong, fix the design doc first and record the change (Spec vs reality).

CLOSE SESSION
  8. Run the local checks: .\task.ps1 lint, test (and integration when a service is available).
  9. Update docs/STATUS.md (task done, evidence, next three actions).
     Tick/annotate docs/TASK_BOARD.md.
     Update design/ADR Spec vs reality if reality differed.
     Add a CHANGELOG.md "Unreleased" line if behaviour or docs changed.
 10. Commit (see §3) and push if a remote exists.
 11. End the session with the repo in a state where the next person can see what is true.
```

One task per session is a successful session. Do not batch three tasks and leave the board
inaccurate.

## 2. Skills — when to invoke which

Matches `EXECUTION_PLAYBOOK.md`; the skill list is available through OpenCode's `skill` tool.

| Situation | Skill | Required output |
|---|---|---|
| New milestone or ambiguous slice | `brainstorming` | agreement on pass criteria and non-goals |
| Spec exists, slice into tasks | `writing-plans` | tasks of 1-2 h in `docs/superpowers/plans/` if needed |
| Writing code | `test-driven-development` | failing test exists first |
| Metric surprising or bug | `systematic-debugging` | root cause + evidence before fix |
| Before merging a slice | `requesting-code-review` | real review, not self-praise |
| About to say "done" | `verification-before-completion` | command output / test log shown |
| Merge/tag | `finishing-a-development-branch` | clean merge, tag if release |
| 2+ independent tasks | `subagent-driven-development` | parallel execution with isolated worktrees |

## 3. Branches, commits, pull requests

- **Branch naming:** `m<N>-<short-slug>` for a milestone's ongoing work (e.g., `m1-foundation`),
  or `m<N>/<task-id>-<slug>` for a task branch (e.g., `m1/m1-t02-domain-transitions`).
- **Commit unit:** one task / one behavioural change. Message form `type: imperative`, lowercase
  after the colon, no emoji — e.g. `test: cover retry after worker timeout`,
  `fix: reject stale claim on guarded update`, `docs: add M2 design spec`.
- **Allowed types:** `feat`, `fix`, `test`, `docs`, `chore`, `refactor`, `perf`.
- **Before commit:** lint + tests for the touched area pass. Before a gate: full suite + report.
- **Commit messages describe the change, not the process** — "the retry test covers attempt
  exhaustion" is better than "finished session 3".
- **If a test fails and the fix is not obvious:** stop, invoke systematic-debugging, write the
  root cause down in the milestone report's "Worse than expected" section or the bug note.
- **No rewriting pushed history to look tidy.** If pushed, leave it.

## 4. Definition of Ready for a task

- The task ID exists in `TASK_BOARD.md` and the milestone doc.
- Its "Done when" has an observable check.
- No unresolved design question blocks it (open questions are listed in the design doc).
- Dependencies are done (no `blocked` task started).

## 5. Definition of Done for a task

- The behaviour is implemented through the public contract or documented interface.
- Tests cover normal, boundary, concurrent (where relevant) and failure cases.
- No test was weakened to make CI green; skipped tests due to missing services are marked
  `unverified", not "pass".
- Lint + typecheck + relevant tests pass locally (and in CI when the pipeline exists).
- `TASK_BOARD.md`, `STATUS.md`, CHANGELOG updated.
- Design/ADR updated if reality differed (`Spec vs reality`), no silent drift.
- If the task produces a number for a report: raw data exists under `reports/local/`, a
  reproduce command exists, environment recorded.

## 6. Milestone gate

Run through the checklist in `WORKING_RULES.md` §Milestone gate and the scoring view in
`REVIEW_RUBRIC.md` before marking the next milestone ready. A gate is passed only when:

- [ ] each checklist line has a test/command/report link;
- [ ] any item that is not done is written as `not done` with the reason in the milestone
  report — never omitted;
- [ ] the milestone's report is complete and follows `REPORT_TEMPLATE.md`;
- [ ] the next milestone's first task is unblocked and its design is still accurate.

## 7. When to stop and ask the owner (Nguyen Hong Nhat Long)

Stop coding and surface the question rather than guessing when:

- the change would alter a public contract in a design doc or ADR;
- a security invariant is involved (sandbox boundary, secrets, policy order, approval binding);
- a new dependency or service is proposed;
- a test would need to be weakened or skipped for lack of a real service;
- the task would take more than 2× the estimate and the reason is a design gap;
- the environment cannot provide a dependency (e.g., Docker absent for M2).

## 8. Keeping docs honest

| Doc | Update when |
|---|---|
| `STATUS.md` | every session |
| `TASK_BOARD.md` | status change per task |
| `CHANGELOG.md` | user-visible behaviour or docs change |
| `docs/design/NNN §Spec vs reality` | after implementation or measurement differs |
| `docs/adr/NNN` | decision accepted, changed, or superseded |
| `reports/<name>.md` | numbers exist and a script reproduces them |
| `CLAIMS_REGISTER.md` | a claim becomes measured or a target changes |
| `RISK_REGISTER.md` | new risk, trigger hit, risk retired |

A number not in a committed report does not go into the README, a CV, or LinkedIn.
