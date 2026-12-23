# model_cost

| Field | Value |
|---|---|
| Report | `model_cost` |
| Milestone | M4 |
| Status | `complete` |
| Date | 2026-12-23 |
| Commit | `01e2089` + M4-T17 working tree |
| Question | Are per-run budgets pre-checked, post-accounted, versioned and honest about unknown? |
| Design | [design/004-mcp-gateway-policy.md](../docs/design/004-mcp-gateway-policy.md) §5.8–5.9, §7 |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro, Python 3.12.10, in-memory repository + FakeClock + deterministic `FakeModelProvider` (no paid API call; network not used) |
| Reproduce | `.venv\Scripts\python.exe scripts/model_cost_sample.py --output reports/local/model_cost.json`; `.venv\Scripts\python.exe -m pytest tests/unit/test_model_cost_sample_script.py tests/unit/test_model_budgets.py tests/unit/test_model_gateway.py tests/api/test_budget_api.py -q`; PG: `DATABASE_URL=postgresql+psycopg://agent:agent@localhost:55432/agent_platform .venv\Scripts\python.exe -m pytest tests/integration/test_budgets_postgres.py tests/integration/test_model_gateway_postgres.py -m integration -q` |
| Raw data | `reports/local/model_cost.json` (git-ignored; deterministic byte-identical rerun, SHA-256 `221B02D15D730E4F52416EE8CA40E7146667B06542FAB9BFBE27C41A3E24BEF6`) |

## 1. Measured

Pricing table `v1` (in-memory `PricingTable`, USD per 1,000 tokens):
`fake/echo` input **1.0**, output **2.0**; cost = `quantize6((prompt_tokens*1.0 + completion_tokens*2.0)/1000)`.
Every `model_calls` row records `pricing_version="v1"`. Input pre-check estimate is deterministic
`ceil(UTF-8 bytes / 4)` (minimum 1). Limits are per run: tokens-in / tokens-out / cost USD.

| Scenario | Limits (in/out/$) | Prompt bytes (est. in) | Max out | Provider usage (in/out) | Outcome | Called / overrun | Detail | `cost_usd` | Budget used (in/out/cost/overruns) |
|---|---|---|---:|---|---|---|---|---|---|
| `inside_budget` | 100/50/1.0 | 5 (2) | 20 | 60/20 | succeeded | true / false | null | **0.100000** | 60/20/0.100000/0 |
| `precheck_refuse_tokens_in` | 5/50/1.0 | 40 (10) | 10 | none (calls 0) | budget_exceeded | false / false | `tokens_in_limit` | NULL | 0/0/0.000000/0 |
| `precheck_refuse_output_tokens` | 100/5/1.0 | 2 (1) | 20 | none (calls 0) | budget_exceeded | false / false | `tokens_out_limit` | NULL | 0/0/0.000000/0 |
| `precheck_refuse_cost` | 100/50/0.01 | 2 (1) | 20 | none (calls 0) | budget_exceeded | false / false | `cost_limit_usd` | NULL | 0/0/0.000000/0 |
| `post_overrun_tokens_out` | 100/50/10.0 | 2 (1) | 20 | 80/60 | budget_exceeded | true / **true** | `tokens_out_limit` | **0.200000** | 80/60/0.200000/**1** |
| `post_overrun_cost` | 1000/1000/0.1 | 2 (1) | 20 | 80/60 | budget_exceeded | true / **true** | `cost_limit_usd` | **0.200000** | 80/60/0.200000/**1** |
| `tokens_unknown_missing` | 100/50/1.0 | 2 (1) | 10 | NULL/NULL | tokens_unknown | true / false | null | **NULL** | 0/0/0.000000/0 |
| `tokens_unknown_partial` | 100/50/1.0 | 2 (1) | 10 | 10/NULL | tokens_unknown | true / false | null | **NULL** | 0/0/0.000000/0 |

Additional observations:

- **Pre-check**: all three refusal cases (`tokens_in_limit`, `tokens_out_limit`, expected
  `cost_limit_usd`) return `budget_exceeded` with `called=false`, `overrun=false`, `cost_usd=NULL`,
  provider calls **0**, budget counters unchanged, and one refusal `model_calls` row `outcome=budget_exceeded`, `tokens_unknown=false`, tokens/cost NULL, pricing version recorded.
- **Post-call overrun**: provider is called; known usage 80/60 exceeds the output limit (50) or
  cost limit (0.1 at cost 0.2). The full usage/cost is recorded (`called=true`, `overrun=true`),
  response text is withheld (`text=NULL`), and `overruns` increments **0 → 1** exactly once.
- **Unknown usage**: missing both or only partial usage gives `outcome=tokens_unknown`,
  `tokens_unknown=true`, `cost_usd=NULL`, budget counters/overruns unchanged (never zero-cost
  budget consumption). Provider text is returned (`unmetered` / `partial`).
- **Deterministic sample**: two runs of `scripts/model_cost_sample.py` produce byte-identical
  JSON (sequential UUIDs in the script, fake clock, fake provider).
- **Provider modes**: deterministic `FakeModelProvider` is measured above (8 scenarios).
  `OpenAICompatibleProvider` (`/chat/completions`) was exercised only through `httpx.MockTransport`
  in `tests/unit/test_model_gateway.py` for request shape/bearer key/usage/error/malformed
  handling; **no paid real-provider call was made** (no API key/budget used in M4).
- **PG persistence**: `tests/integration/test_budgets_postgres.py` (2) and
  `tests/integration/test_model_gateway_postgres.py` (1) verify migration `0009_m4_budgets`
  upgrade/downgrade, exact/overrun/unknown/pricing-version accounting and `GET /runs/{id}/budget`
  on PostgreSQL 16.

### Gate checklist (from milestone doc)

- [x] token/cost quotas and reporting demonstrated with a local/mock model or measured API —
  deterministic fake measured table above; pre-check refuses before provider, post-accounting
  exact/overrun; HTTP adapter contract tested without paid API
- [x] unknown accounting labelled honestly; pricing version recorded — `tokens_unknown=true`
  and `cost_usd=NULL` for missing/partial usage; every `model_calls` row records `pricing_version="v1"`

## 2. Worse than expected

- **No real paid provider measurement.** The report proves deterministic fake accounting and the
  OpenAI-compatible HTTP adapter contract, not actual token counts or costs from a live paid
  provider. Real provider usage is only as accurate as the provider's reported `usage` fields;
  absent/partial usage stays explicitly unknown.
- **Pre-check estimates are approximate by design:** input estimate is `ceil(bytes/4)` and output
  is the caller's requested `max_output_tokens`; a provider can still return more than requested
  or cost more, which is why post-call overruns are recorded rather than hidden.
- **Rate limiting (M4-T15) is a best-effort per-process count** per `(run, tool)` (default 20),
  not a distributed atomic quota; cross-run/team budgets are out of scope.
- **`tokens_unknown` rows do not increment overruns or consume budget** because the platform has
  no numbers to charge; repeated unknown-usage calls are bounded only by the separate per-tool
  rate limit and run timeout, and this is an accepted M4 limitation rather than a zero-cost claim.

## 3. Decision

- Accept the deterministic fake as the M4 cost-accounting evidence (milestone gate explicitly
  allows local/mock model); keep default provider fake unless `MODEL_PROVIDER_URL` is configured,
  with `MODEL_PROVIDER_API_KEY` env-only.
- Keep pricing version stored on every `model_calls` row (`v1` here; `local-free-v1` default for
  unconfigured runs) so a later price change never rewrites historical rows.
- Keep post-call token/cost overruns recorded honestly with full usage, withheld response text,
  and `overruns` increment; keep missing/partial usage as `tokens_unknown=true`, `cost_usd=NULL`,
  no budget delta.
- Document that a live paid-provider measurement is deferred to a future milestone/report if a
  paid API and budget are available; the HTTP adapter and cost path are already covered by
  contract/unit/integration tests.

## 4. Next

1. M4-T17 close: accept ADR 006, fill design 004 Spec vs reality, update reports index (10/15),
   and keep M1–M3 regression suites green.
2. Post-M4: carry the fake-provider cost sample forward into M5 version-diff fixture runs
   (`tokens_in`/`tokens_out`/cost metrics) and consider a budgeted real-provider spot measurement.
3. Future operations: if multi-worker quotas matter, revisit a shared/distributed quota service
   (ADR 006 revisit trigger) rather than relying on the per-process rate limit.

## 5. Limitations

- Measured only on deterministic `FakeModelProvider` with an in-memory repository/FakeClock on
  Windows 11 / Python 3.12.10; no network calls, no real provider latency/tokenization/billing.
- The deterministic sample does not model provider price changes mid-run beyond a fixed `v1`;
  historical row immutability across pricing versions is covered by `tests/unit/test_model_budgets.py`
  and `tests/unit/test_model_gateway.py`.
- `tokens_unknown` rows return provider text with no usage; the platform never reports cost zero.
- `reports/local/model_cost.json` is git-ignored; commit hash in this report reflects the T17
  working tree state at report authoring and the report numbers are reproducible by the command
  above (deterministic SHA-256 recorded).
