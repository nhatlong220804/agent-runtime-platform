# Demo Script (M6-T11 / recorded at M6-T12)

**Target:** 60–90 second screen recording (video/GIF), linked from the README `## Demo`
section. **Status:** recorded at M6-T12 (2026-12-24) — [`demo/demo.mp4`](demo/demo.mp4)
(**87.6 s**, 1280×720, H.264/AAC, ~2.4 MB), poster [`demo/poster.png`](demo/poster.png).
The MP4 is a terminal-style walkthrough rendered from **live command output captured on
2026-12-24** with synthesized voice-over and on-screen captions (not a raw desktop screen
recording); the version-diff scene uses the committed `reports/version_diff.md` fallback.

| Field | Value |
|---|---|
| Audience | reviewer who wants to see one real run, one failure/recovery, one policy denial and one version diff in under 90 s |
| Preconditions | captured on Windows 11 + Docker Desktop with Python 3.12; replaying needs `.venv` (`.\task.ps1 setup`) and a sibling `02-rag-agent` checkout + `rag` extra only for the full diff replay |
| Recording notes | terminal/console outputs are verbatim from live commands; no secrets/tokens on screen; narration is synthesized (Microsoft Zira) and shown as captions |
| Recorded timings | 0.0–5.5 s title/status; 5.5–21.0 s live run (`compose` start 51.5 s incl. rebuild, ready 200, smoke run `ae74a6d6-19dd-454f-a22b-d5b3c9489384`); 21.0–39.5 s PostgreSQL outage (degraded 3.99 s, live 200, recovered 0.26 s); 39.5–55.4 s policy denial (`audit_sample.py` 4 audit rows + policy matrix 19 passed in 1.17 s); 55.4–74.7 s version diff (report fallback); 74.7–87.6 s close |
| Evidence | `docs/demo/demo.mp4`, `docs/demo/poster.png`, `reports/clean_start.md`, `reports/runbook_exercise.md`, `reports/policy_adversarial.md`, `reports/m4-audit_sample.md`, `reports/version_diff.md`, `reports/release_review.md` §4 |

## Narration beats

- **One design decision (15–25 s):** PostgreSQL is the authoritative run/event ledger; Redis/RQ
  only carries run ids. Every state transition is guarded by status + attempt token/row version,
  so a stale worker affects zero rows and only the worker writes terminal state.
- **One failure (20–35 s):** a dependency outage is made visible, not hidden: `/health/ready`
  returns 503 (`database=error`) while `/health/live` stays 200; after the service returns,
  readiness recovers and history is unchanged. A second honest failure: the workspace benchmark
  missed its >=40–60% speedup target, so no speedup is claimed; and one unreproduced 60 s
  queued-run delay during the runbook exercise is recorded rather than omitted.

## Scene plan (target 60–90 s total)

### 0:00–0:10 — Open + status (10 s)

- Show README top: **"v0.1.0 release candidate — not production-ready"**, 30-second read table
  and the evidence-at-a-glance row.
- Narration: "This is a durable, sandboxed agent runtime with policy-gated tools, budgets,
  version-diff evaluation and a console; every number in the README links to a committed report."

### 0:10–0:25 — One real run (15 s)

```powershell
docker compose up -d --build
curl.exe http://localhost:8000/health/ready
.\task.ps1 smoke
```

Expected (verified in M6-T08 / `reports/runbook_exercise.md`): all six long-running services
healthy, `migrate` and `workspace-init` exited 0, `/health/ready` 200
`{"status":"ok","checks":{"database":"ok","queue":"ok"}}`, smoke prints a run id with status
`succeeded`, attempt 1, ordered events `run.created, run.queued, run.started, run.succeeded`,
then `smoke: ok` and `console smoke: ok`.

Optional cutaway: open `http://localhost:8088/runs`, show the run with status badge and timeline
(the console static service proxies `/api/` to the API).

Narration (design decision): "PostgreSQL owns run state and events; Redis/RQ only carries run
ids. Every transition is a guarded update on status + token, so a stale writer changes zero rows
and the worker is the only terminal writer."

### 0:25–0:42 — Failure and recovery (17 s)

```powershell
docker compose stop postgres
curl.exe -i http://localhost:8000/health/ready   # 503 database=error, queue=ok
curl.exe -i http://localhost:8000/health/live    # 200 ok
docker compose start postgres
curl.exe -i http://localhost:8000/health/ready   # 200 ok
```

Expected (verified in M6-T08, `reports/runbook_exercise.md`): readiness degrades in ~4 s with
503 `{"status":"degraded","checks":{"database":"error","queue":"ok"}}`; liveness stays 200;
after `start postgres` readiness returns 200 in well under 1 s and no run was marked succeeded by
a fallback path. History is durable; no local fallback exists.

Narration (one failure): "Dependencies are allowed to fail loudly: readiness returns 503 and
liveness stays 200, so orchestration does not kill a healthy API during a database outage.
Separately, our workspace benchmark missed its speedup target and one 60 s queue delay seen
during the runbook exercise remains unexplained and recorded — we did not claim either away."

### 0:42–0:58 — Policy denial (16 s)

Run the deterministic audit/policy sample (no services required):

```powershell
.venv\Scripts\python.exe scripts\audit_sample.py
```

Show in the JSON output: a successful `search_policy` tool call, a schema-invalid call marked
`denied` before any provider invocation with its policy rule id/version/effect, a
`require_approval` call that creates a pending approval and blocks the run, and the
`approval.decide` audit row. The same matrix is covered by
`.venv\Scripts\python.exe -m pytest tests/adversarial/test_policy_matrix.py -q` (19 tests,
18/18 matrix rows, fail-closed 1/1; `reports/policy_adversarial.md`).

Optional cutaway: `tests/unit/test_tool_rate_limit.py` or the policy matrix row for
`policy_service_unavailable` → `denied` (`policy_unavailable`), showing fail-closed behavior.

Narration: "Every tool call goes through the gateway. Policy is evaluated in deterministic
order; errors fail closed; an approval is bound to one run, attempt and tool call and is
one-time; the audit row records why without raw arguments or secrets."

### 0:58–1:18 — Version diff (20 s)

**Full replay (if the sibling RAG checkout + `rag` extra are available):**

```powershell
python scripts/run_real_version_diff.py --base-url http://localhost:8000 `
  --preregister reports/local/version_diff_preregistration.json `
  --output reports/local/version_diff.json
# then open http://localhost:8088/diffs and the created diff
```

**Committed-evidence fallback (always available, used for the short recording if the RAG
project is absent):** open `reports/version_diff.md` and show the persisted diff summary:
150/150 compared, 0 excluded, **44 `outcome_changed`** (all answered→refused, answered 120→76),
30 unanswerable refused by both versions, 0 new/fixed failures, 1 single-sample
`latency_regression` (no significance claim), cost/tokens NULL with 150 unknown. If a seeded
demo diff is available, show the console `/diffs/:id` provenance, summary, regressions,
exclusions and per-case explanation.

Narration: "The diff is paired and explainable: both versions run the same fixture set, unknown
cost/tokens stay NULL rather than zero, and every outcome change carries flags/explanations.
This is one model/config change at N=1 — a regression signal, not an accuracy benchmark."

### 1:18–1:25 — Close (7 s)

- Return to README: link reports index, runbook and rollback drill; state "not production-ready;
  accepted risks and unmeasured SLO gaps are listed; first release tag is `v0.1.0`."
- End card: repository URL, report index, `docs/RUNBOOK.md`.

## If recording is cut short

A 60 s version keeps scenes 0:10–0:25 (real run), 0:25–0:42 (DB outage failure/recovery),
0:42–0:58 (policy denial) and 0:58–1:18 (version diff summary) and drops the README intro/close
voice-over. Do not fabricate outputs: every command shown must be executed live or replaced by
the committed report excerpt.
