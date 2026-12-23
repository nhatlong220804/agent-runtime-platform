# m4-audit_sample

| Field | Value |
|---|---|
| Report | `m4-audit-sample` (supporting evidence, not one of the 15 milestone gate reports) |
| Milestone | M4 |
| Status | `complete` |
| Date | 2026-12-23 |
| Commit | branch `m4-t14-low` (independent M4-T14 trial; see git log) |
| Environment | Windows 11 Pro, Python 3.12.10; deterministic in-memory repository/FakeClock/FakeToolAdapter with sequential UUIDs for the sample; PostgreSQL 16 integration test run against local `ap-m3-pg` (Docker Desktop 4.103.0 / Engine 29.10.2) |
| Reproduce | `.venv\Scripts\python.exe scripts/audit_sample.py --output reports/local/audit_sample.json` (byte-identical JSON each run); `.venv\Scripts\python.exe -m pytest tests/unit/test_audit_history_sanitisation.py tests/unit/test_audit_sample_script.py tests/api/test_history_audit_api.py -q`; PG: `DATABASE_URL=postgresql+psycopg://agent:agent@localhost:55432/agent_platform .venv\Scripts\python.exe -m pytest tests/integration/test_history_audit_postgres.py -m integration -q` |
| Raw data | `reports/local/audit_sample.json` (git-ignored; deterministic full JSON) |

## 1. Measured

Deterministic sample context: `run_id=00000000-0000-0000-0000-000000000006`,
`attempt_token=00000000-0000-0000-0000-000000000009`,
`approval_id=00000000-0000-0000-0000-000000000011`. Running the generator twice produced the
same SHA-256 (`120F3DB7F45C96C754E7D776AC55B0AC37840D5E2A6926CFEDC960EF27178734`).

### `GET /audit?run_id=00000000-0000-0000-0000-000000000006` (4 rows)

| ts | actor | action | tool | version | decision | reason_code | approval_id |
|---|---|---|---|---|---|---|---|
| 2026-01-01T09:00:01Z | tool_gateway | tool.call | search_policy | 1.0.0 | allow | null | null |
| 2026-01-01T09:00:02Z | tool_gateway | tool.call | search_policy | 1.0.0 | deny | schema_invalid | null |
| 2026-01-01T09:00:03Z | tool_gateway | tool.call | query_sql | 1.0.0 | require_approval | approval_required | 00000000-0000-0000-0000-000000000011 |
| 2026-01-01T09:00:04Z | alice | approval.decide | query_sql | 1.0.0 | approve | null | 00000000-0000-0000-0000-000000000011 |

Every row carries `run_id=00000000-0000-0000-0000-000000000006` and
`attempt_token=00000000-0000-0000-0000-000000000009`; `require_approval` also carries
`meta.policy_rule_id=00000000-0000-0000-0000-000000000005` and `meta.rule_version=1`.
`approval.decide` carries `meta.status=approved` and `meta.step=3`.

### `GET /runs/{id}/tool-calls` (3 rows, summary only)

| step | tool | version | status | policy_rule_version | policy_effect | result_summary | reason_code |
|---|---|---|---|---|---|---|---|
| 1 | search_policy | 1.0.0 | succeeded | 1 | allow | `status=ok`, `output_count=1`, `output_bytes=80`, `truncated=false`, `raw_cap_exceeded=false` | null |
| 2 | search_policy | 1.0.0 | denied | null | null | null | schema_invalid |
| 3 | query_sql | 1.0.0 | awaiting_approval | 1 | require_approval | null | approval_required |

History exposes `args_hash`, `args_summary` (`keys`, `size_bytes`), policy rule/version/effect,
latency and compact `result_summary`; the adapter's `RAW-OUTPUT-MUST-NOT-APPEAR` marker and raw
arguments are absent from the response.

### Checks

| Check | Result | Evidence |
|---|---|---|
| Audit query has actor/run/attempt/tool/version/decision/reason | pass | table above; API + PG tests |
| Legacy meta/actor secrets and summaries redacted at read time | pass | `tests/unit/test_audit_history_sanitisation.py`; API/PG tests assert `[REDACTED]`/`[REDACTED_EMAIL]`, secret substrings absent |
| Deterministic sample | pass | two generator runs byte-identical SHA-256 `120F3DB7...` |
| Explicit ordering | pass | history by `(step, id)`; audit by `(ts, id)` in API layer independent of repository order |
| Unknown/malformed run | pass | history/audit 404 `run_not_found`; empty run -> `items: []` |
| Approval audit trail | pass | pending approval on `require_approval`, `approval.decide` approve row with actor/approval_id |
| Local suites | pass | 510 non-integration collected (505 passed, 5 Windows-only skips), 78 integration passed, ruff clean |

## 2. Worse than expected

No target missed for M4-T14; the sample is deterministic in-process evidence, not a real
provider/tool performance measurement. `GET /audit` remains unpaginated in M4 (documented
limitation). No production defects were found; test fixes were limited to path-with-slash 404
shape and advancing FakeClock so a legacy injected row sorts last.

## 3. Decision

- Read-only projections with explicit API-level sorting and read-time sanitisation
  (`redact_text` for text fields, `sanitize_fields` for summaries/meta). Policy rule lookups
  are cached per request, avoiding repeated queries for repeated rule ids.
- `scripts/audit_sample.py` patches `uuid.uuid4` with a sequential generator only inside the
  script context so the sample JSON (including IDs) is byte-identical across runs.

## 4. Next

1. M4-T15 - full adversarial matrix named tests + `reports/policy_adversarial.md`.
2. M4-T16 - prompt-injection through real `search_policy` output; no follow-on action.
3. M4-T17 - accept ADR 006, Spec vs reality, reports index, M4 gate.

## 5. Limitations

- Sample uses deterministic in-memory fixtures and fixed FakeClock timestamps; UUIDs are
  sequential in the script only.
- Audit endpoint is unpaginated in M4; scope by `run_id` for large histories.
- Sanitisation covers known sensitive keys/credentials/e-mail patterns; it is not a general DLP
  system.

## 6. Gate checklist

- [x] History endpoint shows status, policy rule/version/effect, latency, compact summary
- [x] Audit query returns sanitised rows with actor/run/attempt/tool/version/decision/reason
- [x] Redacted audit sample shows useful data without secrets/raw bodies
- [x] Unknown/malformed run and empty history covered
- [x] PostgreSQL persistence/read path verified
