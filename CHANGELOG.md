# Changelog

All notable changes to this repository. Format based on Keep a Changelog; versions follow
semantic versioning once `v0.1.0` is tagged (M6).

## [Unreleased]

### Added — documentation phase (2026-12-17)

- `ROADMAP.md`, `docs/PROJECT_CHARTER.md`, `docs/CONSTRAINTS.md`, `docs/NVIDIA_ENGINEERING_BAR.md`,
  `docs/WORKING_RULES.md`, `docs/TEST_STRATEGY.md`, `docs/SECURITY_BASELINE.md`,
  `docs/OBSERVABILITY_AND_EVIDENCE.md` — the original planning set.
- Design docs `docs/design/000-design-template.md` and `001-runtime.md` … `006-production-delivery.md`
  (M1-M6 specs: contracts, data models, failure modes, measurement protocol, Spec vs reality).
- ADRs `docs/adr/001-foundation-stack.md` (accepted) and `002` … `010` (proposed) covering
  workspace store, sandbox isolation, triggers, recovery fencing, policy/approval, observability,
  diff semantics, console stack, deployment/CI.
- Milestones `docs/milestones/M1-foundation.md` … `M6-production-delivery.md` expanded to
  task-level plans with gate checklists, evidence lists and an NVIDIA reviewer lens per milestone.
- Working documents: `docs/README.md` (docs map), `docs/STATUS.md`, `docs/TASK_BOARD.md`
  (all tasks M1-T01 … M6-T13), `docs/WORKFLOW.md`, `docs/RISK_REGISTER.md`,
  `docs/CLAIMS_REGISTER.md`, `docs/ENVIRONMENT_MATRIX.md`, `docs/REVIEW_RUBRIC.md`,
  `docs/INTERVIEW_PREP.md`, `docs/REPORT_TEMPLATE.md`, `docs/GLOSSARY.md`, `docs/SLO.md`,
  `docs/RUNBOOK.md`, `docs/THREAT_MODEL.md`.
- `README.md`, this changelog, `LICENSE` (MIT), `.gitignore`, `.github/pull_request_template.md`,
  `reports/README.md`, `reports/_TEMPLATE.md`.
- Status lines corrected so docs do not claim implementation: M1 status is "design accepted;
  implementation not started"; design 001 status is "design accepted; implementation not started".

### Measured

Nothing yet. No code, tests or reports exist; all reports are `not started`.

## [0.1.0] — not released

Planned at M6 gate (tag `v0.1.0`).
