# Risk Register

Reviewed at every milestone gate. Each risk has an owner (always Nguyen Hong Nhat Long unless
noted) and an early signal that tells us it is happening before it bites.

## Project and schedule risks

| ID | Risk | Likelihood | Impact | Mitigation | Early signal | Status |
|---|---|---|---|---|---|---|
| R-01 | Six milestones take longer than available time; later milestones lack evidence | high | high | milestones ordered by JD value; cut optional items first, never cut tests/measurements; status says what is not done | a report is `in progress` at planned gate | open |
| R-02 | Docker unavailable on the dev machine blocks M2 integration and benchmark | medium | high | M2-T01 environment check first; if absent, fix environment (WSL2/Docker Desktop) or use a runner with a daemon; never claim benchmark numbers from CI runners | `docker info` fails | closed — Docker Desktop 4.103.0 / Engine 29.10.2 (WSL2) installed and verified locally 2026-12-17 (`reports/m2-environment.md`) |
| R-03 | Local Python 3.12 vs project's 3.12 requirement mismatch; services (PostgreSQL/Redis) not installed locally | medium | medium | SQLite/in-memory unit tests locally; integration tests run in CI or compose | import errors / missing service errors | open |
| R-04 | Scope inflation: M2 absorbs registry/S3/gVisor, M4 a framework, M5 a dashboard | medium | high | non-goals in every design; new service or dependency needs an ADR; milestone gate checks scope | PR mentions a non-goal tool | open |
| R-05 | Design docs drift from implemented behaviour | medium | medium | Spec vs reality section in every design; gate requires fill | design says X, tests assert Y | open |
| R-06 | Unsupported performance or security claims leak into README/CV | medium | high | CLAIMS_REGISTER blocks numbers without reports; reviewer lens checks wording | README contains a number with no report link | open |
| R-07 | Over-strict absolute benchmark/performance gates on shared CI runners cause flakes | medium | medium | heavy jobs nightly/dispatch; compare same-run baseline; no absolute public-runner thresholds | CI green on rerun without code change | open |
| R-08 | Repo time spent on docs instead of code | low | medium | docs phase closed; next session starts at M1-T01; STATUS shows 0 code and next actions | session ends with only markdown changes | open (watch) |
| R-09 | TOEIC 595/280, English interview confidence | medium | high | README/design docs in English are practice; INTERVIEW_PREP outlines; real interview prep before applying | answers not fluent in 60 s | open |
| R-10 | NVIDIA Summer 2027 eligibility: "enrolled for the duration of the internship"; graduated Nov 2026 | high | high | confirm eligibility before investing heavy time; if ineligible, treat 04 as portfolio for junior full-time AI Agent Platform / Backend roles; do not misstate enrollment on the application | an application form asks for current enrollment | open (must confirm) |

## Technical risks carried by milestone

| ID | Risk | Milestone | Likelihood | Impact | Mitigation | Early signal |
|---|---|---|---|---|---|---|
| T-01 | Heartbeat/lease write load at 50 concurrent runs | M3 | medium | medium | measure heartbeat cost during load test; tune TTL/interval | p95 rises with running count |
| T-02 | Reaper double-recovers or races a completion | M3 | low | high | guarded updates by attempt_token; property tests | recovery count > attempts |
| T-03 | Redis restart loses queued dispatch | M3 | medium | medium | reconciliation scan re-enqueues by run id; durable state in PostgreSQL | queued rows older than reconcile age |
| T-04 | Reactive scheduler fires a duplicate slot when instances overlap | M3 | low | high | advisory lock + unique trigger_key | duplicate `run.created` for one slot |
| T-05 | Cache-state noise makes snapshot speedup unreproducible | M2 | high | high | report cold and warm separately; randomised order; raw JSON; hardware line | > 20% swing between repeats |
| T-06 | Hashing dominates naive copy for many small files | M2 | medium | medium | profile first; report where method loses; consider packing only if measured | sha256 > 50% of snapshot time |
| T-07 | Path traversal / symlink escape in manifest restore | M2 | low | high | normaliser + symlink rule + tests; reject whole manifest | any test accepts `..` or absolute path |
| T-08 | Partial snapshot / corrupt blob looks successful | M2 | low | high | hash verify on read and after write; fail closed | restore reports success with missing file |
| T-09 | MCP Python SDK API churn (v2: FastMCP → MCPServer) | M4 | medium | medium | pin exact version in pyproject; thin adapter; fake adapter in tests | import errors after `pip install -U` |
| T-10 | Prompt-injection test is a toy | M4 | medium | medium | use real search_policy output containing injected text; assert no follow-on action | reviewer says the attack would not work |
| T-11 | Approval/resume state machine complexity | M4 | high | medium | explicit state table; one resume path; property tests | > 1 way to resume a run |
| T-12 | Cost accounting approximate for real provider | M4 | medium | medium | `tokens_unknown` + pricing_version; pre-call caps where provider allows | cost filled without provider usage |
| T-13 | Unregistered tool still callable directly | M4 | low | high | gateway is the only invoke path; test asserts denial | MCP client import outside gateway |
| T-14 | Two real RAG versions hard to line up | M5 | medium | high | thin adapter over 02 parameters; run identical fixtures; don't rebuild RAG | > 1 day on adapter without a diff |
| T-15 | Frontend scope creep / flaky Playwright | M5 | medium | medium | three views only; seeded fixtures; wait on API responses; retry only infra | new route beyond the three; flake without code change |
| T-16 | kind/k3s resource limits on dev machine | M6 | medium | medium | single-node kind, small requests; record which cluster ran | `kind create cluster` fails |
| T-17 | "production-ready" wording slips into README | M6 | medium | high | limitations section; release notes say not production-ready; review checklist | README uses the phrase |
| T-18 | Secret or PII leaks in logs, audit, console bundle | M2-M6 | low | high | redaction tests; bundle secret scan; no secret values in fixtures | test finds a secret pattern |
| T-19 | Session loses context of design decisions; re-decides differently | all | medium | medium | STATUS + design docs + ADR are authoritative; ADR lists rejected options | new decision contradicts accepted ADR |

## Retired risks

| ID | Retired because | Date |
|---|---|---|
| — | — | — |

## Review log

| Date | Reviewed by | Changes |
|---|---|---|
| 2026-12-17 | docs phase | initial register created; M1-M6 risks seeded from milestone docs |
