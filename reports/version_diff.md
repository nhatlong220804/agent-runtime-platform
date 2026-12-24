# version_diff

| Field | Value |
|---|---|
| Report | `version_diff` |
| Milestone | M5 |
| Status | `complete` |
| Date | 2026-12-24 |
| Commit | `3e74fd0` (M5-T12) + M5-T13 working tree |
| Question | Do two real RAG versions produce a paired, explainable diff (>=1 regression or honest negative)? |
| Design | [design/005-version-diff-console.md](../docs/design/005-version-diff-console.md) §5.3, §7 |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro, Python 3.12.10, local PostgreSQL 16 + Redis 7 containers (`localhost:55432`/`56379`), sibling `02-rag-agent` checkout; `RUNNER=rag`, `RAG_PROJECT_PATH=...\02-rag-agent`, `RQ_SIMPLE_WORKER=true`, `DIFF_WORKER_ENABLED=true`; API + worker + diff-worker processes on `127.0.0.1:8000` |
| Reproduce | `python scripts/run_real_version_diff.py --base-url http://127.0.0.1:8000 --preregister reports/local/version_diff_preregistration.json --output reports/local/version_diff.json --timeout 900` (setup commands in [RUNBOOK](../docs/RUNBOOK.md); optional extra `pip install -e ".[dev,rag]"`) |
| Raw data | `reports/local/version_diff.json`, `reports/local/version_diff_preregistration.json` (git-ignored) |

## 1. Measured

### Versions and pre-registered expected direction

The expected direction was written to `reports/local/version_diff_preregistration.json`
**before** creating the versions and posting `POST /diffs`:

| Side | Version | Purpose | Settings that differ | Other config |
|---|---|---|---|---|
| Baseline | `rag-banking-assistant@1.0.0` (`3975d155-6ce6-441f-9c08-37af313b1505`, config hash `c1c78f0f...f39de1921`) | current behaviour | `min_overlap=0.3` | workload `rag-banking-assistant`, chunking `fixed` size 800 overlap 120, `retrieval_k=5`, model `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, tools `[]`, prompt_ref = `prompt_ref_for_text(PROMPT_TEXT)` |
| Candidate | `rag-banking-assistant@1.1.0` (`3c426dbd-ebb2-41f2-96ec-f1ad044f61a3`, config hash `69cec17c...781ad363`) | deliberate one-setting change | `min_overlap=0.95` | identical apart from the version label and `min_overlap` |

**Expected direction (stated before running):** raising `min_overlap` from 0.30 to 0.95
makes the extractive answerer refuse more often, so some questions that baseline answered
should become `refused` (`outcome_changed` regressions) while unanswerable questions stay
`refused`; no new failures, no outcome improvements and no cost delta (the extractive
answerer makes no LLM calls).

### Fixture set and provenance

| Item | Value |
|---|---|
| Fixture set | `rag-golden-v2-all` (`db165967-4b63-4338-89b4-dcb84dafb7c8`), generator `rag_golden_set`, subset `all` — full golden v2, 150 questions (120 answered by baseline + 30 unanswerable) |
| Fixture-set content hash | `004ae4a6acb0b84d2fa5b2c9e4304f0109d2635aa13d961b87b8c23af5b5083d` |
| Diff id | `3628da47-d6bb-4ca6-92b9-d94a505e2916` |
| Diff settings | `concurrency=4`, `timeout_seconds=60`, `max_attempts=1`, `wait_timeout_seconds=1200` |
| Provenance | runner `rag`; `concurrency_base=4`, `concurrency_candidate=4`; `uncontrolled=false`; `latency_threshold={min_ms: 50, relative_percent: 20}`; timeout 60 s; max attempts 1; fixture hash + both config hashes stored |
| Timestamps (UTC) | created `2026-12-24T08:27:44.282775Z`, started `08:27:44.375788Z`, finished `08:28:32.988624Z` (~48.6 s; the script took 49.4 s) |

### Paired outcomes (all 150 fixtures)

Both sides completed every run: baseline 150/150 `succeeded`, candidate 150/150
`succeeded`; 150 compared, **0 excluded**, 150 persisted `diff_items`.

| Base \ Candidate | `answered` | `refused` | Total base |
|---|---|---|---|
| `answered` | **76** | **44** (`outcome_changed` only; not a failure class) | 120 |
| `refused` | 0 | 30 | 30 |
| Total candidate | 76 | 74 | 150 |

- `outcome_changed`: **44** — all `answered -> refused`, exactly the pre-registered direction.
- `new_failure`: **0**; `fixed_failure`: **0** (no side turned into a failed/timed-out run).
- `answered_base`: 120; `answered_candidate`: 76; 30 unanswerable fixtures were `refused` on
  both sides.
- Regression list = **45** items: the 44 `outcome_changed` items plus 1
  `latency_regression` item. No item has `cost_delta` (cost unknown).
- Cheaper-but-worse check: the candidate did not look better by being cheaper; it answers
  **44 fewer** questions (76 vs 120) and every one of those is flagged as a regression.
  Answer correctness/groundedness is **not** scored here; `answered`/`refused` is the typed
  outcome from the workload, so the report does not claim baseline answers were correct.

### Regressions, explanation codes and exclusions

- 44 `outcome_changed` items, each with explanation code `outcome_changed` (outcome class
  differs, `answered -> refused`).
- 1 `latency_regression` item: `q-057`, base 31 ms -> candidate 97 ms (delta +66 ms,
  threshold `max(50 ms, 20% of 31 ms) = 50 ms`). It is a **single paired observation**; no
  confidence interval or significance claim is made and it is treated as noise-prone.
- 0 `new_failure`, 0 `fixed_failure`, 0 exclusions, 0 stale/missing runs.
- Explanation samples fetched through `GET /diffs/{id}/items/{fixture}`:
  `q-003`, `q-019`, `q-021`, `q-022`, `q-023` (all `outcome_changed`, answered -> refused) and
  `q-001` (`refused -> refused`, included as a both-refused control). Each response carries
  base/candidate run ids, outcomes, latency, null cost/tokens, flags and explanation codes.
- The first compared item (`q-001`) had base latency 7208 ms vs candidate 28 ms because the
  baseline run built the RAG index in-process before answering; later runs reuse the cached
  evaluator/index. That is a warm-up artifact, not a candidate speed-up claim.

### Latency and cost/tokens (unknowns stay unknown)

| Metric | Base | Candidate | Delta | Notes |
|---|---|---|---|---|
| Answered | 120 | 76 | -44 | 44 outcome regressions |
| Refused | 30 | 74 | +44 | 30 unanswerable + 44 newly refused |
| Failed / timed out / cancelled | 0 | 0 | 0 | both sides 150/150 succeeded |
| Latency | per-pair single sample | per-pair single sample | 1 flagged regression (`q-057` +66 ms) | run latency includes worker/DB/RLS overhead; base `q-001` includes ~7 s index build; no aggregate latency claim |
| `cost_delta_sum` | — | — | `null` | 150 pairs unknown cost (`unknown_cost_n=150`) |
| `tokens_in_sum` / `tokens_out_sum` | — | — | `null` | 150 pairs unknown tokens (`unknown_tokens_n=150`) |

Unknown cost/tokens are persisted as `null` (never zero-filled) because the real
`ExtractiveAnswerer` is retrieval/extraction-based and records no LLM usage; the workload
adapter returns no token/cost counters. `uncontrolled=false` because both sides used the same
concurrency, timeout, attempts, runner and fixture hash.

## 2. Worse than expected

- **The first attempt failed** with `error_code=diff_worker_error`: RQ's default 180 s job
  timeout killed the diff job because each per-run job rebuilt the RAG index (~7 s x 300
  runs). Fixed in M5-T12 by caching the evaluator/index per worker process and running the
  in-process RQ `SimpleWorker` (`RQ_SIMPLE_WORKER=true` on Windows; selectable on POSIX),
  plus raising the diff job RQ timeout to `7300 s` (covers `wait_timeout_seconds` max 7200 s).
  The failed row was left behind; the successful run above is a clean second run after Redis
  flush and fresh local DB state. Do not count the failed row as evidence.
- **The single latency flag is not a stable performance result.** Latency in this run is
  single-sample end-to-end RQ/DB latency, and the baseline first case includes index build;
  one 31 -> 97 ms flag from 150 pairs is reported for transparency, not as a finding.
- **No cost/token signal exists for this workload.** All 150 pairs are unknown. The cost/token
  delta path is exercised by deterministic unit tests, not by this real diff; a future
  LLM-backed workload adapter would be needed to measure cost.
- **Outcome class is not answer quality.** `answered`/`refused` is the only typed outcome;
  this diff proves the platform detects a deliberate stricter-refusal change, not that the
  baseline's 120 answers were correct or that the 44 new refusals were wrong answers.
- **Local PostgreSQL diff rows were not kept as the primary artifact.** The local DB is
  shared with integration tests that reset state; the raw evidence JSON files under
  `reports/local/` are the retained source for every number above. Re-running the script
  against a fresh DB recreates an equivalent diff (new diff id, same fixtures/config).

## 3. Decision

- Accept the diff as the M5 real two-version evidence: two actual
  `rag-banking-assistant` versions executed under recorded controlled conditions on the same
  150-question fixture set, with immutable config hashes and fixture identity stored, paired
  per-case rows and exclusions, and at least one found regression (44 `outcome_changed`, plus
  1 noisy latency flag).
- Accept ADR 008 diff semantics as implemented: paired fixture comparison, `uncontrolled`
  suppression, explicit exclusions, unknown cost/tokens as `null`, no small-N significance
  claim.
- Do not claim the candidate is better or worse on answer quality, latency, or cost from this
  report beyond the measured outcome flips and unknowns.

## 4. Next

1. M5-T13 completes the remaining report (`console_e2e.md`), accepts ADR 008/009, fills
   design 005 Spec vs reality, and adds the static console service to compose smoke.
2. Hand-off to M6: compose/SLO/Playwright CI evidence; optional future work is an LLM-backed
   workload with measured tokens/cost and an answer-grounding metric to complement typed
   outcomes.
3. Re-run `scripts/run_real_version_diff.py` after any evaluator/cache change; keep the
   pre-registration file alongside the raw JSON.

## 5. Limitations

- One model (`sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`), one
  retrieval configuration (`retrieval_k=5`, fixed chunking 800/120) and one deliberate
  setting change (`min_overlap` 0.3 -> 0.95) on one golden set; results do not generalise to
  other versions, models, corpora or thresholds.
- No answer-correctness, citation-precision or human/LLM-judge metric was scored; only typed
  outcomes, latency and (unknown) cost/tokens.
- Latency is single-sample and includes worker/RQ/DB overhead; no repeated trials, CIs or
  aggregate significance test.
- The workload runs against a sibling `02-rag-agent` checkout via `RAG_PROJECT_PATH`; the
  optional `rag` extra is not installed in CI, where unit tests inject a fake evaluator.
- Raw JSON and pre-registration are git-ignored under `reports/local/`; this report records
  the key values.

## 6. Gate checklist

- [x] immutable version/config provenance and fixture identity stored — both config hashes,
      fixture-set hash and fixture id persisted in diff provenance
- [x] two actual versions execute in controlled conditions — real `ExtractiveAnswerer` over
      the sibling RAG corpus, both 150/150 succeeded, same concurrency/timeout/attempts
- [x] comparisons include per-case explanations and exclusions — 150 `diff_items`, 0
      exclusions, flags/explanation codes and 6 fetched single-item explanation samples
- [x] regression thresholds and missing-data behaviour unit tested — M5-T05/T06 unit and
      integration suites (threshold boundary, unknown cost/tokens never zero, exclusion)
- [x] report shows at least one found regression or honest negative result — 44
      `outcome_changed` regressions + 1 single-sample latency flag, with limitations stated
