# Threat Model

**Status:** reviewed at M6-T10 (2026-12-24) — all 28 threats have a final status with
evidence link(s); accepted risks name a reason and are listed in README limitations/release
notes. `mitigated (test)`, `mitigated (design)`, `accepted (reason)` or `out of scope`; no
blank rows. This document extends `SECURITY_BASELINE.md` (trust zones, secrets, sandbox
baseline).

## Trust zones

| Zone | What | Trust level | Boundaries |
|---|---|---|---|
| Z1 Public clients | webhook senders, API callers, console browser | untrusted input, idempotency keys, payloads | validate at API edge; HMAC for webhooks; bounded sizes |
| Z2 Control plane | FastAPI API, service layer | trusted to make policy decisions; never executes untrusted tool/agent code | owns run/policy state; no sandbox execution in API process |
| Z3 Data & queue | PostgreSQL 16, Redis 7/RQ | trusted services, private network | credentials via env; queue carries run ids only; durable state in PostgreSQL |
| Z4 Worker | worker process with Docker daemon client | trusted to claim runs and invoke the gateway; holds the only Docker socket | never exposes socket to agent containers; writes guarded by attempt token |
| Z5 Sandbox container | packaged agent execution per run | **untrusted** | non-root, cap-drop ALL, no-new-privileges, read-only rootfs where supported, tmpfs workspace, pids/mem/cpu/wall limits, network none (M2) |
| Z6 Workspace store | content-addressed blobs + manifests | passive content; no authorization by hash/path | path normaliser; escaping symlinks rejected; corrupt blob fails closed |
| Z7 MCP servers/tools | registered external/internal tools | output is **untrusted data** | gateway only invocation path; schema validation; envelope + truncation + redaction; never policy input |
| Z8 Model providers | LLM API (M4) | external | budget pre-check/post-accounting; no secrets in prompts; pricing version recorded |
| Z9 Console | static React bundle served by nginx | read-only client | public API only; runtime token; no DB/queue/admin access; bundle scanned for secrets |
| Z10 Admin/approver | policy editors, approval deciders | trusted humans in scope | decisions recorded with actor + reason; no anonymous decisions; static token model is a known limitation |

## Assets

Run history and audit rows; workspace data of a run; policy rules and approval decisions; model
budgets/cost records; secrets (DB, queue, webhook HMAC, API token, model API key); host resources.

## Threats and status

Columns: threat → mitigation (control) → evidence/test → status at M6. `planned` means the
control is designed for the milestone; it becomes `mitigated (test)` only when the named test
passes.

| # | Threat | Zone | Control (design) | Evidence / test | Milestone | Status |
|---|---|---|---|---|---|---|
| TH-01 | SQL write / multi-statement / injection through `query_sql` | Z7/Z6 | statement validator (single SELECT/WITH) + read-only connection (`mode=ro`) + allowlist + row limit + statement timeout | [policy_adversarial.md](../reports/policy_adversarial.md) matrix; `tests/unit/test_rag_tools.py` (guard/RO/limit/timeout) | M4 | mitigated (test) |
| TH-02 | Unregistered or unknown-version tool called | Z7 | registry keyed (server, name, version) + schema hash; gateway only invoke path; deny before provider call | [policy_adversarial.md](../reports/policy_adversarial.md) matrix; `tests/adversarial/test_policy_matrix.py` (unregistered/unknown version) | M4 | mitigated (test) |
| TH-03 | Oversized / schema-invalid tool arguments | Z7 | JSON-schema validation + args max bytes | [policy_adversarial.md](../reports/policy_adversarial.md) matrix; `tests/unit/test_tool_argument_validation.py`; `tests/api/test_tool_calls_api.py` | M4 | mitigated (test) |
| TH-04 | Prompt injection in tool output changes policy or triggers follow-on action | Z7/Z4 | output is untrusted data; never policy input; no follow-on call without its own policy decision; envelope + redaction; test with real `search_policy` output | [policy_adversarial.md](../reports/policy_adversarial.md) T16; `tests/adversarial/test_prompt_injection_workload.py`; `tests/unit/test_result_envelope.py` | M4 | mitigated (test) |
| TH-05 | Model/tool budget runaway | Z8/Z4 | per-run token/cost limits + input caps + call timeout + tool call count rate limit; pre-check + post-accounting with overruns | [model_cost.md](../reports/model_cost.md); [policy_adversarial.md](../reports/policy_adversarial.md) rate limit; `tests/unit/test_model_budgets.py`; `tests/unit/test_tool_rate_limit.py` | M4 | mitigated (test) |
| TH-06 | Approval replay / reuse across attempts or tool calls | Z2/Z10 | approval bound to (run_id, attempt_token, tool_call_id); one-time `used_at`; expiry; stale status | [policy_adversarial.md](../reports/policy_adversarial.md); `tests/unit/test_approval_service.py` (`used_at` replay); `tests/adversarial/test_policy_matrix.py` | M4 | mitigated (test) |
| TH-07 | Path traversal / symlink escape in workspace restore | Z6/Z5 | manifest path normaliser; reject absolute/`..`; symlink targets must stay inside root; reject whole manifest | [sandbox_security.md](../reports/sandbox_security.md); `tests/unit/test_workspace_manifest.py`; `tests/integration/test_sandbox_workspace.py` | M2 | mitigated (test) |
| TH-08 | Corrupt or missing blob / partial snapshot reported as success | Z6 | hash verify on read and after write; fail closed; integrity test | [sandbox_security.md](../reports/sandbox_security.md); `tests/unit/test_blob_store.py` (missing/corrupt fail closed); `tests/unit/test_workspace_verify.py` | M2 | mitigated (test) |
| TH-09 | Agent escapes its sandbox / reads host secrets / reaches network | Z5 | per-run Docker container: non-root uid, cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs workspace, pids/mem/cpu/wall limits, network none; secrets as read-only files not env; **no Docker socket exposed** | [sandbox_security.md](../reports/sandbox_security.md); `tests/integration/test_sandbox_isolation.py` (docker inspect, uid 10001, network none) | M2 | mitigated (test) |
| TH-10 | Docker socket exposed to agent code (privileged boundary) | Z4/Z5 | socket kept only by worker process; never mounted into agent container; documented as privileged boundary in ADR 003 | [sandbox_security.md](../reports/sandbox_security.md); [ADR 003](adr/003-sandbox-isolation.md) (worker holds Docker socket; not mounted in sandbox) | M2 | accepted (worker-only socket boundary) |
| TH-11 | Cross-run workspace access via path or hash | Z6 | store is passive; no auth by hash; access mediated by platform APIs (policy question raised in M4) | [sandbox_security.md](../reports/sandbox_security.md); [design 001](design/001-runtime.md)/[002](design/002-sandbox-workspace.md) single-tenant scope | M4/M6 | accepted (single-tenant; store passive) |
| TH-12 | Duplicate scheduler tick creates duplicate runs | Z2/Z3 | advisory lock + deterministic trigger_key unique index | [chaos.md](../reports/chaos.md) duplicate scheduler; `tests/integration/test_scheduler_postgres.py` | M3 | mitigated (test) |
| TH-13 | Webhook replay / forged webhook | Z1 | HMAC-SHA256 over timestamp+body, constant-time compare, ≤300 s skew, delivery-id dedupe | `tests/unit/test_webhooks.py` (HMAC/skew/constant time); `tests/integration/test_webhook_postgres.py` (dedupe) | M3 | mitigated (test) |
| TH-14 | Zombie worker writes terminal after recovery | Z4/Z3 | per-attempt token fencing; guarded updates; zero rows → no event | [chaos.md](../reports/chaos.md) zombie; `tests/unit/test_worker.py`; `tests/integration/test_zombie_postgres.py` | M3 | mitigated (test) |
| TH-15 | Secrets in logs, audit, console bundle, fixtures | all | redaction tests; `.env` ignored; `env_refs` names only; no secret values in audit; bundle secret scan | [m3-observability.md](../reports/m3-observability.md); [image_audit.md](../reports/image_audit.md); [console_e2e.md](../reports/console_e2e.md); `tests/unit/test_logs.py`; `tests/unit/test_image_audit.py` | M2-M6 | mitigated (test) |
| TH-16 | Console bypasses policy or reaches DB/queue | Z9 | static bundle, public API only, runtime token, no DB creds, read-only views, escaped output | [console_e2e.md](../reports/console_e2e.md) e2e/Vitest/bundle scan; [image_audit.md](../reports/image_audit.md); `tests/unit/test_compose_config.py`; `tests/unit/test_k8s_manifests.py` | M5 | mitigated (test) |
| TH-17 | Stale/expired approval still authorises | Z2/Z10 | attempt binding + expiry + `stale` status + `used_at` | `tests/unit/test_approval_service.py` (expired/stale); `tests/unit/test_approval_resume.py`; [policy_adversarial.md](../reports/policy_adversarial.md) | M4 | mitigated (test) |
| TH-18 | Policy service error allows privileged call | Z2 | fail closed on policy errors for privileged actions; explicit reason `policy_unavailable` | `tests/unit/test_policy_service.py`; `tests/adversarial/test_policy_matrix.py` (`policy_service_unavailable` fails closed); [policy_adversarial.md](../reports/policy_adversarial.md) | M4 | mitigated (test) |
| TH-19 | Oversized tool result or log/event payload | Z7/Z3 | result cap 256 KiB raw / 32 KiB to model; truncation flag; event details bounded; logs bounded | `tests/unit/test_result_envelope.py`; `tests/unit/test_output_capture.py`; [policy_adversarial.md](../reports/policy_adversarial.md) (over 256 KiB); [sandbox_security.md](../reports/sandbox_security.md) | M2/M4 | mitigated (test) |
| TH-20 | Unbounded pagination / list endpoints | Z2 | bounded page size (max 100), cursor `after_seq`, no unbounded `GET /runs` | `tests/api/test_api.py`; `tests/api/test_events_api.py`; [event_query.md](../reports/event_query.md) (bounded pages/cursor) | M1/M3 | mitigated (test) |
| TH-21 | Rate-limit burst / queue storm | Z1/Z2 | bounded `rate_limited` responses; per-run tool call budget; webhook dedupe; no queue retry storm | `tests/unit/test_tool_rate_limit.py`; `tests/adversarial/test_policy_matrix.py` (rate-limit burst); [policy_adversarial.md](../reports/policy_adversarial.md) | M4 | mitigated (test) |
| TH-22 | Denial of service by a long/expensive run | Z5/Z4 | wall-clock timeout kill; attempt limits; worker/queue bounds; API p95 design separated from run duration | [sandbox_security.md](../reports/sandbox_security.md); [load_test.md](../reports/load_test.md); [chaos.md](../reports/chaos.md); `tests/integration/test_sandbox_runner.py`; `tests/unit/test_gateway_timeout.py` | M2/M3 | mitigated (test) |
| TH-23 | Malicious MCP server returns malformed or huge reply | Z7 | typed envelope validation; size cap; `malformed_reply` typed failure; no blanket success | [policy_adversarial.md](../reports/policy_adversarial.md) malformed replies; `tests/adversarial/test_policy_matrix.py`; `tests/unit/test_result_envelope.py` | M4 | mitigated (test) |
| TH-24 | Host data exfiltration via the model prompt | Z8 | no secret values in prompt inputs; prompts built by workload from allowed data; no host env in sandbox | [sandbox_security.md](../reports/sandbox_security.md); `tests/integration/test_sandbox_isolation.py`; `src/agent_platform/workloads/rag.py` (fixture text only; no secrets) | M4 | accepted (prompt built from fixtures; no secrets) |
| TH-25 | Kind/compose misconfiguration exposes DB or queue | Z3/Z6 | private network in compose; kind ClusterIP services only; no host ports for DB/Redis; example secrets only | [clean_start.md](../reports/clean_start.md); [k8s_apply.md](../reports/k8s_apply.md); `tests/unit/test_compose_config.py`; `tests/unit/test_k8s_manifests.py` | M6 | mitigated (test) |
| TH-26 | Supply chain of images/dependencies | Z4 | pinned base image digests; pinned Python/npm versions; dependency lock file; no `:latest` in compose | [image_audit.md](../reports/image_audit.md); `tests/unit/test_image_audit.py`; `console/package-lock.json` | M2/M6 | accepted (bases pinned+tested; Python ranges, no CVE scan/SBOM) |
| TH-27 | Rollback loses or hides run history | Z3 | rollback drill confirms counts/last id unchanged; migrations documented; forward-recovery notes | [release_review.md](../reports/release_review.md) §1 rollback drill; `tests/integration/test_migration_m3.py`; `test_migration_m4.py`; `test_migration_m5.py` | M6 | mitigated (test) |
| TH-28 | Someone reads the repo and believes "production-ready" | docs | README limitations; wrong wording in claims register; release notes say not production-ready | README Limitations; `.github/workflows/release.yml` ("Not production-ready" notes); [release_review.md](../reports/release_review.md) | M6 | mitigated (design) |

## Accepted risks / out of scope (explicit)

| Accepted risk | Reason | Compensating note |
|---|---|---|
| Single-host compose is not HA | one machine target; HA out of scope for M6 | "not production-ready" wording; limitations section |
| Dev-grade in-cluster PostgreSQL/Redis (kind) | cluster password handling out of scope for a demo cluster | documented in M6 report; not a template for production |
| Static API token model for console/admin in this scope | no identity provider; small trusted operator group | documented; single-tenant; revisit trigger in ADR 009 |
| At-least-once side effects | distributed-systems limit of DB + queue; not solvable by fencing alone | documented; M2 runner has no external side effects; M4 approvals bound to attempt token |
| No multi-tenant isolation | single-team platform scope | single workspace store; documented as an open question |
| No formal penetration test / certification | out of scope; threat review + adversarial matrix instead | "not a security certification" in README |

## M6 threat review checklist

- [x] every threat row has a status in `mitigated (test)` / `mitigated (design)` / `accepted
      (reason)` / `out of scope`, with an evidence link or explicit reason;
- [x] every accepted risk names a compensating note and appears in README limitations or release
      notes;
- [x] sandbox controls, Docker socket handling, secret flow, output handling and console trust
      are reviewed from the implementation, not only from the design;
- [x] no thread is accepted without a reason; "unlikely" alone is not a reason.

## Review log

| Date | Reviewer | Result |
|---|---|---|
| 2026-12-17 | docs phase | draft created; all controls planned, no implementation to test yet |
| 2026-12-24 | M6-T10 implementation review | 28/28 rows final: 24 mitigated (test/design), 4 accepted with reasons (TH-10 worker-only Docker socket, TH-11 single-tenant/passive store, TH-24 prompt built from fixtures with no secrets, TH-26 supply-chain residuals: base digests pinned/npm lock tested, Python ranges not hash-locked, no CVE scan/SBOM); evidence links to reports/tests; designs/ADRs reviewed (ADR 010 accepted, Spec vs reality updated); implementation/doc inspection only, no formal pen test (accepted risk) |
