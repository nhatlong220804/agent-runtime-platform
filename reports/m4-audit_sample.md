# m4-audit_sample

| Field | Value |
|---|---|
| Report | `m4-audit-sample` (supporting evidence, not one of the 15 milestone gate reports) |
| Milestone | M4 |
| Status | `complete` |
| Date | 2026-12-23 |
| Commit | `424d7f8` + M4-T14 working tree |
| Environment | Windows 11 Pro, Python 3.12.10, deterministic in-memory repository/FakeClock/FakeToolAdapter for the sample; PostgreSQL 16 integration test run against local `ap-m3-pg` (Docker Desktop 4.103.0 / Engine 29.10.2) |
| Reproduce | `.venv\Scripts\python.exe scripts/audit_sample.py --output reports/local/audit_sample.json`; `.venv\Scripts\python.exe -m pytest tests/api/test_audit_history_api.py tests/unit/test_audit_sample_script.py -q`; PG: `DATABASE_URL=postgresql+psycopg://agent:agent@localhost:55432/agent_platform .venv\Scripts\python.exe -m pytest tests/integration/test_audit_history_postgres.py -m integration -q` |
| Raw data | `reports/local/audit_sample.json` (git-ignored; full IDs and JSON) |

## 1. Measured

Run/attempt context for the captured sample:
`run_id=6a008059-082c-433e-a0d0-2869eb9ac3c0`, `attempt_token=9601046f-6dab-40d3-bd64-0ba33e848688`.

### `GET /audit?run_id=6a008059-082c-433e-a0d0-2869eb9ac3c0` (4 rows)

| ts | actor | run_id | attempt_token | action | tool | version | decision | reason_code |
|---|---|---|---|---|---|---|---|---|
| 2026-01-01T09:00:01Z | tool_gateway | 6a008059-082c-433e-a0d0-2869eb9ac3c0 | 9601046f-6dab-40d3-bd64-0ba33e848688 | tool.call | search_policy | 1.0.0 | allow | null |
| 2026-01-01T09:00:02Z | tool_gateway | 6a008059-082c-433e-a0d0-2869eb9ac3c0 | 9601046f-6dab-40d3-bd64-0ba33e848688 | tool.call | search_policy | 1.0.0 | deny | schema_invalid |
| 2026-01-01T09:00:03Z | tool_gateway | 6a008059-082c-433e-a0d0-2869eb9ac3c0 | 9601046f-6dab-40d3-bd64-0ba33e848688 | tool.call | query_sql | 1.0.0 | require_approval | approval_required |
| 2026-01-01T09:00:04Z | alice | 6a008059-082c-433e-a0d0-2869eb9ac3c0 | 9601046f-6dab-40d3-bd64-0ba33e848688 | approval.decide | query_sql | 1.0.0 | approve | null |

The `approval.decide` row carries `approval_id=743e5550-0d7d-4c21-a390-e03e065faa44`; the
`require_approval` tool.call row carries the same `approval_id` and
`policy_rule_id=f747a274-5135-4125-863e-467990c67605`, `meta.rule_version=1`.

### `GET /runs/{id}/tool-calls` (3 rows, summary only)

| step | tool | version | status | policy_rule_version | policy_effect | latency_ms | result_summary | reason_code |
|---|---|---|---|---|---|---|---|---|
| 1 | search_policy | 1.0.0 | succeeded | 1 | allow | 0 | `status=ok`, `output_count=1`, `output_bytes=80`, `truncated=false`, `raw_cap_exceeded=false` | null |
| 2 | search_policy | 1.0.0 | denied | null | null | null | null | schema_invalid |
| 3 | query_sql | 1.0.0 | awaiting_approval | 1 | require_approval | null | null | approval_required |

History rows expose `args_hash`, `args_summary` (`keys`, `size_bytes`), policy rule id/version/effect,
latency, output size, compact `result_summary` and `audit_id`; they contain no `output`/`data`
payload (the handler's raw marker `RAW-PAYLOAD-NOT-IN-HISTORY` is absent from the response).

### Sanitisation and endpoint checks

| Check | Result | Evidence |
|---|---|---|
| Audit query shows actor/run/attempt/tool/version/decision/reason | pass | sample table above; `tests/api/test_audit_history_api.py`, PG `tests/integration/test_audit_history_postgres.py` |
| Legacy audit meta secrets redacted at read time | pass | `password`/`token`/`input` -> `[REDACTED]`, Bearer/key=value/e-mail text redacted, actor email -> `[REDACTED_EMAIL]`; no secret substring in response |
| History summaries sanitised | pass | injected `result_summary` secrets redacted; no raw output/arguments returned |
| Run filter + ordering | pass | `/audit?run_id=` filters to one run sorted `(ts, id)`; `/audit` returns all rows sorted |
| Unknown/malformed run | pass | `GET /runs/{id}/tool-calls`, `GET /audit?run_id=` -> 404 `run_not_found` |
| Empty history | pass | `{run_id, items: [], count: 0}` |
| PG persistence + approval audit | pass | PG integration test: 3 tool_call rows + 5 audit rows incl. approval.decide and sanitised injected row |
| Local suites | pass | 506 non-integration collected (501 passed, 5 Windows-only skips), 78 integration passed, ruff clean |

## 2. Worse than expected

No target was missed for this task. The sample run uses the deterministic in-memory stack and
fake adapter, so it proves response shape and sanitisation, not real-tool latency or throughput;
real `search_policy`/`query_sql` execution through the gateway is covered by the M4-T13 PostgreSQL
test. `GET /audit` is intentionally unpaginated for M4 (bounded by the small test/demo history);
pagination is a recorded follow-up if audit volume grows.

## 3. Decision

- Keep audit/history as read-only views with **defence-in-depth sanitisation** at response time
  (`sanitize_fields`/`redact_text`), even though writers already store summaries/IDs only. This
  prevents legacy or accidentally sensitive metadata from leaking through the query API.
- History returns compact summaries plus policy rule id/version/effect without reconstructing raw
  tool results; raw payloads are never persisted in `tool_calls`/`audit_events`.
- `GET /audit?run_id=` returns all matching rows sorted `(ts, id)`; unknown/malformed run ids are
  404 `run_not_found` consistent with run endpoints.

## 4. Next

1. M4-T15 - write and run the full adversarial matrix (design §5.7), each row a named test;
   `reports/policy_adversarial.md` expected vs actual.
2. M4-T16 - prompt-injection scenario via real `search_policy` output; policy unchanged, no
   follow-on tool call.
3. M4-T17 - accept ADR 006, fill Spec vs reality, update reports index and close the M4 gate.

## 5. Limitations

- Sample values come from the deterministic in-memory fixture (FakeClock starts at
  `2026-01-01T09:00:00Z`; UUIDs are generated per run); raw JSON is under `reports/local/` and
  not committed.
- This report does not measure model cost or policy latency; those belong to `model_cost.md` and
  `policy_adversarial.md`.
- Sanitisation redacts known secret/PII patterns and sensitive keys; it is not a general DLP
  guarantee for arbitrary novel formats. Audit `meta` is already limited to IDs, steps, statuses
  and outcome flags by writers.

## 6. Gate checklist

- [x] History endpoint returns status, policy rule, latency and compact result summary
- [x] Audit query endpoint returns sanitised rows with actor/run/attempt/tool/version/decision/reason
- [x] Redacted audit sample shows useful rows without secrets or raw bodies
- [x] Unknown/malformed run handling and empty history tested
- [x] PostgreSQL persistence/read path verified (1 integration test)
