# Contributing

Thanks for taking a look at the project. It is built in small, verifiable slices; the same
habits apply to any change.

## Setup

```powershell
.\task.ps1 setup      # .venv + editable install with dev extras
.\task.ps1 lint       # ruff check src tests scripts
.\task.ps1 test       # unit + API tests (no services required)
```

Integration tests need real services:

```powershell
# PostgreSQL 16 + Redis 7 (CI service containers or compose)
alembic upgrade head
pytest -m integration    # PostgreSQL/Redis + Docker sandbox suites
```

The Docker sandbox tests use `python:3.12-slim` (pulled automatically if missing) and skip
when the `docker` CLI is not on `PATH`.

## Change checklist

- **Test first.** Add or update a failing test for the behaviour or failure mode, then make it
  pass with the smallest honest change. Correctness includes boundaries, stale writers and
  failure cases, not only the happy path.
- **Keep invariants.** Terminal states stay immutable; only the worker writes terminal state
  for sandbox runs; every transition is a guarded update; Redis carries run ids only.
- **Do not weaken tests to make CI green.** A test skipped for a missing service is reported as
  unverified, not as passing.
- **Record drift.** If implementation differs from a design or ADR, update its `Spec vs reality`
  section or supersede the ADR; do not silently edit the spec.
- **Keep design notes current.** When a lesson, failure mode, benchmark or design change affects
  architectural patterns or production trade-offs (cold start, isolation depth, observability
  scope), update [`docs/design_notes.md`](docs/design_notes.md) and add an update-log row with
  evidence.
- **Log the work session.** When a work session ends, append an entry to the current milestone's
  work log (`docs/sessions/M1.md` … `docs/sessions/M6.md`), separated from the previous entry by a
  horizontal rule (`---`). Record what happened, what was delivered and its evidence, problems and
  fixes, progress and the predicted next step. Do not number sessions; append rather than rewrite
  earlier entries.
- **Numbers need evidence.** Add measured numbers to the README only after they appear in a
  committed report under `reports/`; add the claim to `docs/CLAIMS_REGISTER.md` first.
- **Update the board.** When behaviour or docs change, update `docs/STATUS.md`,
  `docs/TASK_BOARD.md`, the relevant report and `CHANGELOG.md` (`Unreleased` section).

## Commits and pull requests

- Keep one behavioural change per commit. Use `type: imperative` with a lowercase summary:
  `feat: add bounded output capture`, `fix: reject symlink target escaping root`,
  `test: cover duplicate claim`, `docs: record M2 environment`.
- Allowed types: `feat`, `fix`, `test`, `docs`, `chore`, `refactor`, `perf`.
- PR descriptions should state what changed, the commands/tests run, the measured result (if
  any), known limitations and the next step.

## Where things live

- New behaviour usually needs: code under `src/agent_platform/`, tests under `tests/`, a design
  or ADR note if a contract or trade-off changes, and a report if a number is claimed.
- Designs: `docs/design/`; decisions: `docs/adr/`; milestone plans and gates:
  `docs/milestones/`; reports index: `reports/README.md`; docs map: `docs/README.md`.

## Questions and security

Open an issue for design questions or bugs. Report security problems privately as described in
[`SECURITY.md`](SECURITY.md).
