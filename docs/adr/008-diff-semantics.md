# ADR 008 — Version Diff Semantics: Paired Fixtures, Explicit Unknowns, No Unjustified Significance

| Field | Value |
|---|---|
| Status | accepted (implemented M5-T04..T06, T12-T13) |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/005-version-diff-console.md |

## Context

M5 compares two versions of an agent. A naive approach (subtract two global averages) hides
per-case flips, lets a cheaper-but-worse candidate look better, treats missing runs as zero and
overclaims significance on small samples. The diff tool lines up runs of two versions, compares
outcomes, duration and cost signals, and highlights regressions, with a simple view in the
console.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Global averages only | trivial | hides regressions; not defensible in review | rejected |
| Paired fixtures, controlled config, per-case diff (chosen) | shows flips; exclusions explicit; provenance recorded | needs fixture set and controlled runs; more schema | chosen |
| Compare arbitrary existing runs | cheap | confounded by config/concurrency/time; can mislead | rejected as default |
| LLM judge as the only outcome metric | natural language | non-deterministic, self-graded, prompt injectable | rejected; judge score may be recorded as a calibrated extra metric, never ground truth |
| p-values on all deltas | looks rigorous | small N, multiple comparisons; implies precision we don't have | rejected; paired counts and raw deltas first, CIs only with justified method |
| Treat unknown cost as zero | simple sums | makes unknown look free; hides missing accounting | rejected; unknown stays null and is counted |

## Spec vs reality

| Spec said | Reality was | Change made |
|---|---|---|
| Diff job runs both versions on the same fixture set with same concurrency/timeout/attempts and records provenance; differing concurrency marks `uncontrolled` | Implemented: `DiffWorker` creates paired base/candidate runs on one fixture set; provenance stores both config hashes, fixture hash, concurrency sides, `uncontrolled`, timeout/attempts/wait bound and latency threshold | None; `uncontrolled` suppresses `latency_regression` with `latency_uncontrolled` explanation |
| Outcomes normalise to six classes and unknown/invalid become explicit exclusions | Implemented: workload evaluator returns `answered`/`refused`; `failed`/`timed_out`/`cancelled` map from terminal run status; missing/invalid outcomes become exclusions (`base_missing_run`, `candidate_timeout`, `invalid_outcome`) | None |
| Latency threshold `delta_ms >= max(50 ms, 20% of base)` on completed pairs; cost delta with unknown propagation; unknown never zero | Implemented in `diff/compare.py` with boundary tests; summary sums are `null` when any compared pair is unknown, with `unknown_cost_n`/`unknown_tokens_n` counts; `cost_delta` flagged above threshold | Cost/tokens measured from `model_calls`; extractive RAG workload records none, so the real diff reports all 150 pairs unknown rather than zero |
| Missing/invalid runs explicit exclusions; regressions include `outcome_changed`/`new_failure`/`latency_regression` and separate `fixed_failure` | Implemented in `GET /diffs/{id}` and `/items` with exclusion reasons, flag filters and single-item explanations; `POST /diffs` has no idempotency key (duplicate submissions create separate jobs; UI disables submit while pending) | No change; idempotency key left out of v1 as decided in design 005 §9 |
| Paired counts and raw deltas first; CIs only with justified method; no small-N significance claim | Real diff reports paired counts, 44 `outcome_changed` regressions and 1 single-sample `latency_regression` as a noise-prone flag; no CI or p-value claimed | None |
| Real two-version evidence (>=1 regression or honest negative) | Achieved: baseline `min_overlap=0.3` vs candidate `0.95` on the full 150-question golden set produced 44 `answered -> refused` regressions in `reports/version_diff.md` | Fixture note: golden v2 has 150 questions (120 answered + 30 unanswerable), not the older 130-question v1 count |

## Decision

- A diff job runs both versions on the **same fixture set** with the same concurrency, timeout and
  recorded environment; provenance includes config hashes, fixture hash, concurrency, environment,
  started/finished timestamps. If concurrency differs, the diff is marked `uncontrolled` and no
  latency regression is flagged.
- Outcomes normalise to a small set: `answered`, `refused`, `failed`, `timed_out`, `cancelled`,
  `unknown`; per-case metrics are nullable.
- Regression rules: `outcome_changed` always flagged; `new_failure` / `fixed_failure` from
  outcome classes; `latency_regression` when `delta_ms >= max(50 ms, 20% of base)` on completed
  cases; `cost_delta` reported with unknown propagation. Unknown cost/tokens are never zero.
- Missing or invalid runs become explicit `exclusions` with reasons, never silent zeros.
- Report paired categorical counts, raw deltas and the exclusion list. Confidence intervals only
  with a justified method and sufficient N; no significance claim from small samples.
- Judge-derived quality keeps its calibration status from the RAG project; self-grades are not
  described as ground truth.

## Consequences

- Positive: the diff can explain every regression at the fixture level; provenance answers "what
  exactly changed" (config hash, fixture hash, environment).
- Negative (accepted trade-off): diffs cost twice the runs (base + candidate) and a worker slot;
  blocked by `rag-banking-assistant` having two runnable configurations.
- Negative: paired counting does not produce a single headline number; the report must explain
  the counts.
- Harder later: statistical tests (e.g., McNemar/bootstrap) can be added once N is large enough
  and documented, without changing the stored contract.

## Revisit trigger

Reopen if the golden fixture set grows enough that paired deltas need a principled significance
test, or if a workload's outcome cannot be normalised to the six classes without losing meaning
(then add a workload-specific `outcome_detail` field rather than new top-level classes).
