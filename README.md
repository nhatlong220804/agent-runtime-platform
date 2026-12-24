# Agent Runtime Platform

[![ci](https://github.com/nhatlong220804/agent-runtime-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/nhatlong220804/agent-runtime-platform/actions/workflows/ci.yml)

A durable, sandboxed agent runtime: FastAPI API + PostgreSQL run history + Redis/RQ worker,
per-attempt Docker sandbox, content-addressed workspace, policy-gated MCP tool gateway with
one-time approvals and model budgets, version-diff evaluation and a React console - plus an
unreleased M7 **transparent LLM agent demo** (`/agent`: prompt -> model -> governed tool calls
-> final answer with a live structured trace).

> **Status: v0.1.0 released (2026-12-24) - not production-ready**; M7 demo layer added on
> `main` (2026-12-25, unreleased, still not production-ready). Everything below is backed by
> committed reports; accepted risks and gaps are listed under [Limitations](#limitations-and-accepted-risks).
> Release notes: [v0.1.0](https://github.com/nhatlong220804/agent-runtime-platform/releases/tag/v0.1.0)
> (tagged images, checksums, verification matrix and known gaps). M7 evidence:
> [`reports/m7-agent-demo.md`](reports/m7-agent-demo.md).

## 30-second read

| Question | Answer |
|---|---|
| What is it? | A small platform that accepts an agent run, persists its state, dispatches it to a worker, runs the agent in a locked-down Docker container, records every step/event and lets tools be called only through policy, approval and budget gates. |
| What is verified? | Durable/idempotent lifecycle, real PostgreSQL/Redis/RQ behaviour, Docker sandbox isolation, bounded output, crash recovery (kill/zombie/Redis/DB), 18/18 adversarial policy matrix, deterministic model-budget accounting, a real two-version RAG diff, console e2e/accessibility, compose/kind/K8s delivery, CI gates, runbook and rollback drill. See [Evidence at a glance](#evidence-at-a-glance). |
| What is it not? | Not HA, not multi-tenant, no production identity/auth (API token auth is not built), dev-grade K8s PostgreSQL/Redis with an example Secret, no penetration test/CVE scan/SBOM, no claim of production readiness or benchmark speedup. |
| Where do I start? | Read [Quickstart](#quickstart), run the stack, then open [docs/RUNBOOK.md](docs/RUNBOOK.md) for operations and [reports/README.md](reports/README.md) for the complete evidence index. |

## Plain-language overview

A non-technical map of the repository. Think of it as the **operations department of a
customer-service company** handling a request end to end.

### English

| In this repo | Everyday analogy |
|---|---|
| **Run** | One **customer request file** (its own ID and status: newly received, in progress, done, failed…) |
| **PostgreSQL** | The **ledger** recording every request and every step taken — the most trusted source, not word of mouth |
| **Redis / RQ** | A **tray of work tickets** passed to staff; each ticket carries only the request ID, not the whole content |
| **FastAPI API** | **Reception desk**: receives requests, issues request IDs, replies to the customer, exposes the live progress window |
| **Worker** | **Case worker**: takes a ticket from the tray, accepts the file, does the work, reports completion |
| **attempt_token / lease** | A **claim ticket** with a unique number for each attempt + its **expiry time**; the worker must report “still alive” before it expires to renew |
| **Heartbeat** | Every few minutes the worker reports “I am still working on this” |
| **Reaper** | **Shift supervisor**: sees an expired claim with no heartbeat, takes the file back, assigns another worker or marks it failed |
| **Docker sandbox** | **Private workroom**: each file goes into its own room, no network access, bounded time/pages/CPU |
| **Workspace + manifest + CAS** | **Central document store**: originals are stored by content hash; each room receives only a verified copy |
| **run_events** | **Step-by-step journal**: file received → queued → started → succeeded/failed |
| **SSE / event stream** | **Live progress window**: the customer/operator watches updates continuously |
| **Trace / Metrics / Logs** | **Cameras + dashboard + minutes**: see where a file went, how long it took, what failed, whether secrets leaked |
| **MCP tool** | **Specialist tool** such as “search policy” (`search_policy`) or “query data read-only” (`query_sql`) |
| **Tool Gateway** | **Tool control desk**: every tool call must pass here; nobody calls tools directly |
| **Policy** | **Internal rules**: which tools may be used, by whom, when a manager’s approval is required |
| **Approval** | **Manager’s approval slip** — valid only for that file, that attempt, and only once |
| **Budget** | **Spending limit** in tokens/cost for each request |
| **Tests + Reports + Docs** | **Scenario drills + test records + operations manual** |

### Tiếng Việt

Hãy tưởng tượng repo này giống như **cả một công ty dịch vụ xử lý hồ sơ khách hàng** — có quầy
lễ tân, sổ cái, khay đựng phiếu, nhân viên xử lý, phòng làm việc riêng, quản lý ca và ban kiểm toán.

| Trong repo | Ví dụ ngoài đời |
|---|---|
| **Run** | Một **hồ sơ yêu cầu** của khách (mã số riêng, trạng thái: mới nhận, đang làm, xong, lỗi…) |
| **PostgreSQL** | **Sổ cái** ghi mọi hồ sơ và mọi bước đã làm — là nơi đáng tin nhất, không phải lời nói miệng |
| **Redis / RQ** | **Khay đựng phiếu việc** để chuyển cho nhân viên; trên phiếu chỉ ghi mã hồ sơ, không ghi toàn bộ nội dung |
| **API FastAPI** | **Quầy lễ tân**: nhận yêu cầu, cấp mã hồ sơ, trả lời khách, mở cửa sổ theo dõi tiến độ |
| **Worker** | **Nhân viên xử lý**: lấy phiếu trong khay, nhận hồ sơ, làm việc, báo hoàn tất |
| **attempt_token / lease** | **Thẻ nhận việc** có số riêng cho từng lần làm + **thời hạn** của thẻ; hết hạn thì phải báo “còn sống” để gia hạn |
| **Heartbeat** | Cứ vài phút nhân viên báo một tiếng “tôi còn đang làm” |
| **Reaper** | **Quản lý ca trực**: thấy ai quá hạn không báo thì thu hồi hồ sơ, giao người khác hoặc báo thất bại |
| **Sandbox Docker** | **Phòng làm việc kín**: mỗi hồ sơ vào một phòng riêng, không ra mạng, có giới hạn thời gian/giấy tờ/CPU |
| **Workspace + manifest + CAS** | **Kho tài liệu tập trung**: bản gốc được lưu theo mã băm; mỗi phòng chỉ nhận bản sao được kiểm tra toàn vẹn |
| **run_events** | **Sổ nhật ký từng bước**: nhận hồ sơ → vào hàng đợi → bắt đầu làm → hoàn tất/thất bại |
| **SSE / event stream** | **Cửa sổ theo dõi trực tiếp**: khách/người vận hành ngồi xem tiến độ cập nhật liên tục |
| **Trace / Metrics / Logs** | **Camera + bảng điện tử + biên bản**: xem hồ sơ đi qua đâu, mất bao lâu, có lỗi gì, có lộ bí mật không |
| **MCP tool** | **Công cụ chuyên môn** như “tra cứu chính sách” (`search_policy`) hay “hỏi dữ liệu chỉ đọc” (`query_sql`) |
| **Tool Gateway** | **Quầy kiểm soát công cụ**: mọi lời gọi công cụ phải qua đây, không ai được tự gọi trực tiếp |
| **Policy** | **Quy định nội bộ**: công cụ nào được dùng, ai được dùng, khi nào cần sếp duyệt |
| **Approval** | **Phiếu duyệt của sếp** — chỉ có giá trị đúng cho hồ sơ đó, đúng lượt làm đó, dùng một lần |
| **Budget** | **Hạn mức chi tiêu** token/chi phí cho từng hồ sơ |
| **Tests + Reports + Docs** | **Diễn tập tình huống + biên bản kiểm tra + sổ tay vận hành** |

For the full worked example (“late insurance fee” request flow, failure cases and current
capabilities) see [`docs/architecture.md`](docs/architecture.md) and
[`docs/design_notes.md`](docs/design_notes.md).

## Evidence at a glance

Every measured number links to the report that produced it (full list:
[reports/README.md](reports/README.md)). Test-suite counts and live status live in
[docs/STATUS.md](docs/STATUS.md).

| Area | Measured result | Evidence |
|---|---|---|
| Clean start | **45.3 s** no-cache rebuild with warm base images: 25.7 s build + 18.7 s to all six services healthy + 0.8 s smoke (<= 10 min target met); cached 23.1 s + smoke | [`reports/clean_start.md`](reports/clean_start.md) |
| API lifecycle + persistence | Idempotent `POST /runs` (201/200 replay/409), durable PostgreSQL history, Redis/RQ dispatch, SSE/events; full local + real PG/Redis suites green in CI | [`reports/m1-verification.md`](reports/m1-verification.md), [`reports/m3-observability.md`](reports/m3-observability.md) |
| Sandbox + workspace | One container per attempt as uid 10001, cap-drop ALL, no-new-privileges, read-only rootfs, network none, pids/mem/CPU/wall limits, workspace manifest/CAS, fail-closed restore; benchmark >=40-60% speedup target **not met** (no speedup claim) | [`reports/sandbox_security.md`](reports/sandbox_security.md), [`reports/snapshot_benchmark.md`](reports/snapshot_benchmark.md) |
| Load + SLO | 30/50 concurrent: **0 errors**, 30/30 + 50/50 succeeded, GET p95 13.6-26.2 ms met; POST `/runs` p95 **469.31/695.40 ms missed** target (kept visible) | [`reports/load_test.md`](reports/load_test.md), [`docs/SLO.md`](docs/SLO.md) |
| Recovery + chaos | Worker kill recovery **40.565 s**, zombie rejected **40.350 s** (< 60 s target); Redis crash lost 4 jobs → all re-enqueued once in **26.451 s** (AOF preserves jobs in M6 compose); DB outage 503/live 200 recovered 0.444 s; duplicate scheduler → one cron run | [`reports/chaos.md`](reports/chaos.md), [`reports/heavy_ci.md`](reports/heavy_ci.md) |
| Policy, approvals, budgets | 18/18 adversarial matrix rows; fail-closed 1/1; policy latency p95 0.0200 ms; 8 deterministic fake-provider budget scenarios (paid provider spend **unmeasured**); unknown usage → cost NULL | [`reports/policy_adversarial.md`](reports/policy_adversarial.md), [`reports/model_cost.md`](reports/model_cost.md) |
| Version diff | Real two-version RAG diff: 150/150 compared, **44 `outcome_changed`**, 0 new/fixed failures, 1 single-sample latency regression, 30 unanswerable refused, all cost/tokens unknown (NULL) | [`reports/version_diff.md`](reports/version_diff.md) |
| Console | 45 Vitest + 22 Playwright e2e (incl. 10 accessibility tests: 0 axe WCAG A/AA violations light/dark, keyboard flows); bundle scan 0 secret findings | [`reports/console_e2e.md`](reports/console_e2e.md) |
| Images, K8s, CI | Multi-stage non-root images (app ~353 MB, console ~74.6 MB), pinned third-party base digests, 0 secret history hits; kind v0.31.0 K8s v1.35.0 apply steady **30.6 s**, 0 restarts, migrate 1/1 (re-verified 51.9 s after fsGroup); PR gates + nightly 5/5 jobs + release dry-run green | [`reports/image_audit.md`](reports/image_audit.md), [`reports/k8s_apply.md`](reports/k8s_apply.md), [`reports/ci_gates.md`](reports/ci_gates.md), [`reports/heavy_ci.md`](reports/heavy_ci.md) |
| Runbook + rollback | Sections 1–14 exercised; pg_dump restore 0.51 s counts match, workspace verify `ok`; rollback rc.2→rc.1 ready **7.91 s** with history unchanged, rc.2 redeploy 15.27 s | [`reports/runbook_exercise.md`](reports/runbook_exercise.md), [`reports/release_review.md`](reports/release_review.md) |
| Threat + design review | 28/28 threats final (24 mitigated, 4 accepted with reasons); designs 001–006 and ADRs 001–010 accepted with Spec vs reality | [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md), [`reports/release_review.md`](reports/release_review.md) |

## Architecture

```mermaid
flowchart LR
  Client[API client / browser] --> API[FastAPI control plane<br/>runs · schedules · webhooks · chat · MCP registry · tool calls]
  API --> PG[(PostgreSQL 16<br/>runs, run_events, schedules, policy/approval/budget/version/diff tables)]
  API --> Q[[Redis 7 + RQ<br/>run ids only]]
  Q --> Worker[Worker process]
  subgraph Roles[Worker-side roles]
    Work[Run work: claim · heartbeat · retry · sandbox]
    Recovery[Scheduler · reaper · reconciler · RetryScheduler]
  end
  Worker --> Work
  Worker --> Recovery
  Work --> PG
  Recovery --> PG
  Work --> Sandbox[Docker sandbox<br/>one container per attempt]
  Sandbox --> Store[(Workspace store<br/>bounded outputs · manifest v1 · CAS)]
  API --> OBS[Event history + SSE<br/>traces · metrics · JSON logs]
  subgraph Features[Gateway, diff and console]
    Gateway[MCP registry + adapters + gateway<br/>policy · one-time approvals/resume · budgets · RAG tools]
    Diff[Version diff engine<br/>immutable versions + fixture sets + diff worker]
    Console[React console static SPA<br/>nginx :8088 same-origin /api proxy]
  end
  Work --> Gateway
  API --> Diff
  Diff --> PG
  Console --> API
  subgraph Delivery[M6 delivery]
    Ops[Compose + kind manifests<br/>CI gates · nightly · SLO · runbook · rollback drill]
  end
```

Key decisions (see [ADRs](docs/adr)): PostgreSQL is authoritative and Redis/RQ only carries run
ids; every transition is a guarded update so a stale writer affects zero rows; the sandbox
returns facts and only the worker writes terminal state; Docker socket access is a privileged
boundary held only by the worker. More detail: [`docs/architecture.md`](docs/architecture.md).
Supplementary diagram: [HTML](docs/diagrams/architecture-overview.html) ·
[SVG](docs/diagrams/architecture-overview.svg) · [notes](docs/diagrams/README.md).

![Agent Runtime Platform architecture overview](docs/diagrams/architecture-overview.svg)

## Quickstart

Prerequisites: Python 3.12. Local unit/API tests need no database, Redis or Docker; the compose
stack needs Docker Desktop (or Docker Engine + Compose v2). Commands below were exercised on
Windows 11 / Docker Desktop with Compose v5.8.1; Linux/macOS `make` targets mirror them.

```powershell
# 1. Local setup + unit/API verification (no services required)
.\task.ps1 setup          # creates .venv and installs the package with dev extras
.\task.ps1 lint           # ruff check src tests scripts
.\task.ps1 test           # full non-integration suite (see docs/STATUS.md for counts)
npm --prefix console ci
npm --prefix console run lint
npm --prefix console run typecheck
npm --prefix console test
npm --prefix console run build
npm --prefix console run e2e   # Playwright Chromium (npx playwright install chromium)

# 2. Full stack (Docker + Compose v2)
docker compose up -d --build
docker compose ps                             # postgres/redis/api/worker/diff-worker/console healthy; migrate + workspace-init exited 0
curl.exe http://localhost:8000/health/ready   # {"status":"ok","checks":{"database":"ok","queue":"ok"}}
curl.exe http://localhost:8088/healthz        # console static service
.\task.ps1 smoke          # create -> replay -> real worker -> succeeded + ordered events + console check
docker compose --profile prometheus up -d prometheus   # optional: scrape api:8000/metrics on :9090

# 2a. M7 transparent LLM agent demo (optional; model key stays in your shell/env only)
$env:MODEL_PROVIDER_URL = "https://<your-openai-compatible-host>/v1"  # /chat/completions endpoint
$env:MODEL_PROVIDER_API_KEY = "<your-key>"              # never commit or paste into tracked files
$env:AGENT_MODEL = "gpt-6.2-sol"
$env:RUNNER = "auto"                                    # prompt inputs -> LLM runner; echo unchanged
docker compose up -d --build api worker console
docker compose exec worker python scripts/seed_agent_demo.py   # demo MCP tools + allow rules
# open http://localhost:8088/agent, type a prompt, watch the live trace and final answer

# 2b. Kubernetes (kind single node; k3s untested)
kind create cluster --name agent-platform
docker build -t agent-platform:local . ; docker build -t agent-platform-console:local console
kind load docker-image agent-platform:local agent-platform-console:local --name agent-platform
.\task.ps1 k8s-apply      # kubectl apply -k deploy\k8s (or: make k8s-apply)
.\task.ps1 k8s-status     # pods Running/Completed, migrate Job 1/1, PVCs Bound
kubectl -n agent-platform port-forward svc/api 18000:8000
kubectl -n agent-platform port-forward svc/console 18088:8080
# $env:API_BASE_URL="http://127.0.0.1:18000"; $env:CONSOLE_BASE_URL="http://127.0.0.1:18088"; .\task.ps1 smoke

# 3. Integration tests against real PostgreSQL 16 + Redis 7 (CI wires service containers)
#    Point DATABASE_URL / REDIS_URL at local services (compose keeps DB/Redis internal).
.\.venv\Scripts\Activate.ps1
alembic upgrade head
pytest -m integration
```

Create a run against the running stack (see `scripts/smoke.py` for the full replay/poll flow):

```powershell
curl.exe -sS -X POST http://localhost:8000/runs -H "content-type: application/json" -H "Idempotency-Key: readme-example-0001" -d '{"agent_name":"echo","agent_version":"0.1.0","input":{"message":"hello"}}'
```

On Linux/macOS use `make setup`, `make lint`, `make test`, `make test-integration`,
`make smoke` or `make rollback TAG=<tag>` (or the equivalent `python -m ...` commands); activate
`.venv/bin/activate` before calling `alembic`, `pytest` or `python scripts/smoke.py` directly.
Compose publishes API port 8000 and console port 8088 (plus optional Prometheus 9090);
PostgreSQL and Redis stay internal to the compose network. Environment variables are documented
in [`.env.example`](.env.example); host and container limits are in
[`reports/m2-environment.md`](reports/m2-environment.md). The compose smoke uses the inert
`EchoRunner`; the Docker sandbox runner is covered by integration tests (`RUNNER=sandbox` in CI),
not wired into compose. Migration and rollback operations are in
[`docs/RUNBOOK.md`](docs/RUNBOOK.md).

The sandbox suites need a running Docker daemon and the digest-pinned `python:3.12-slim` image
(pulled if missing). Compatibility: Python 3.12+, Linux/Windows with Docker, PostgreSQL 16,
Redis 7.

## Demo

[![Demo poster: one live run through the real stack](docs/demo/poster.png)](docs/demo/demo.mp4)

**[▶ Watch the 87.6 s narrated demo (MP4, ~2.4 MB)](docs/demo/demo.mp4)** · poster
[`docs/demo/poster.png`](docs/demo/poster.png) · script/transcript
[`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md)

The demo covers one live run (`scripts/smoke.py`, `succeeded` attempt 1, four ordered events), a
PostgreSQL outage and readiness recovery (`503 database=error` in 3.99 s, live 200, recovered in
0.26 s), a real policy-denial audit sample (schema-invalid call denied before any provider call,
approval required and recorded one-time) and the real two-version RAG diff (150/150 compared,
44 `outcome_changed`, unknown cost/tokens stay NULL). It narrates one design decision
(PostgreSQL-authoritative state with guarded/fenced transitions) and one honest failure (workspace
benchmark speedup target missed; one unreproduced 60 s queue delay recorded).

Recording note: the MP4 is a terminal-style walkthrough rendered from **live command output
captured on 2026-12-24** with synthesized voice-over and on-screen captions — not a raw desktop
screen recording. The version-diff scene uses the committed `reports/version_diff.md` fallback
(the full RAG replay needs the sibling RAG checkout and `rag` extra).

## API

| Endpoint | Purpose |
|---|---|
| `POST /runs` | Create a run (`?trigger_type=api` or `chat`); requires `Idempotency-Key`. 201 new / 200 identical replay / 409 conflict / 422 / 503 `queue_unavailable` |
| `GET /runs?status=&agent_name=&trigger_type=&limit=&offset=` | Filtered, newest-first list `{items, limit, offset, count}`; `trigger_type` validated against `api\|chat\|cron\|webhook\|diff` (422 otherwise) |
| `GET /runs/{uuid}` | Run resource or 404 `run_not_found` |
| `GET /runs/{uuid}/events?after_seq=&limit=&offset=` | Event history ordered by `seq`; exclusive `after_seq` cursor (cannot mix with `offset`) |
| `GET /runs/{uuid}/events/stream` | DB-backed SSE stream (`Last-Event-ID` replay, 300 ms poll, `: ping`, closes on terminal) |
| `POST /runs/{uuid}/cancel` | Queued → `cancelled`; running → `cancel_requested=true`; terminal → 409 |
| `POST/GET /schedules`, `PATCH /schedules/{id}` | Cron schedule CRUD, validation, `next_run_at` recompute, enable/disable |
| `POST /webhooks/{source}` | Signed HMAC webhook trigger (±300 s, delivery-id/body-hash dedupe, 201/200/401/404/409/422/503) |
| `GET /metrics` | Prometheus exposition (bounded labels; API-process scrape in compose) |
| `POST/GET /mcp/servers`, `POST /mcp/servers/{id}/discover`, `POST /mcp/servers/{id}/health`, `GET /tools` | MCP server registration, schema-capturing discovery, health ping, tool list |
| `POST/PATCH /policies` | Policy admin: scope/effect/conditions/priority/enabled rules, versioned supersede, idempotent PATCH, audit |
| `GET /approvals?status=`, `POST /approvals/{id}/decide` | Approval list/decide (approve/deny, idempotent repeat, 409 `decision_conflict`/`approval_expired`/`approval_stale`, audit `approval.decide`) |
| `GET /runs/{uuid}/budget` | Run budget limits/used/remaining, overruns and per-limit flags; USD 6dp strings |
| `GET /runs/{uuid}/tool-calls`, `GET /audit?run_id=` | Tool-call history and sanitised audit query (redacted at read time; no raw bodies) |
| `POST /tool-calls` | Gateway path: validate args → ownership/replay → policy (fail-closed) → bounded invoke → envelope → persisted tool call/audit; `require_approval` returns 202 and blocks the run for one-time approved resume |
| `POST/GET /agents/{name}/versions`, `GET /agent-versions/{id}` | M5 immutable version registry (canonical config hash, content-addressed prompt ref, M4 tool references; duplicate 409) |
| `POST/GET /fixture-sets`, `GET /fixture-sets/{id}` | M5 fixture sets (explicit items or vendored RAG golden-set subsets); paginated items |
| `POST/GET /diffs`, `GET /diffs/{id}`, `GET /diffs/{id}/items`, `GET /diffs/{id}/items/{fixture}` | M5 async version diff jobs, provenance/summary/regressions/exclusions, paginated filterable items, case explanation |
| `GET /health/live`, `GET /health/ready` | Liveness; readiness = database + queue (503 typed) |

Domain errors use `{"error": {"code", "message"}}`; FastAPI validation 422s use
`{"detail": [...]}`. The inert `EchoRunner` takes `message` (required, <= 2000 chars) and
optional `work_seconds` (0-30) / `fail_times` (0-10); sandbox runs take `image` and `command`.
Contracts and failure modes are in [design docs](docs/design/001-runtime.md) (Spec vs reality
sections).

## Verification and evidence

- **CI** (`.github/workflows/ci.yml`): four PR/push jobs — `lint-test` (ruff, Linux JUnit
  no-skip guard, console lint/typecheck/Vitest/build/Playwright), `integration` (PostgreSQL 16 +
  Redis 7 + Docker sandbox + MCP stdio), `compose-smoke` (build stack, readiness, smoke), and
  `fast-regression` (8-file deterministic snapshot/policy/diff subset). Read-only token
  permissions, concurrency cancel-in-progress and per-job timeouts are set in the workflow.
- **Heavy evidence** is split out of PR gates: `.github/workflows/nightly.yml` (cron +
  dispatch: workspace benchmark matrix, load 30/50, chaos, Playwright, artifact summary) and
  `.github/workflows/release.yml` (tag `v*` + dispatch: tagged images, checksums,
  `gh release create`). Nightly is informational, not a merge gate; `v0.1.0` is the first tag
  release (2026-12-24): workflow run `51583902850` succeeded, publishing
  [`v0.1.0`](https://github.com/nhatlong220804/agent-runtime-platform/releases/tag/v0.1.0)
  with tagged image tarballs + `SHA256SUMS` (downloaded hashes verified).
- **Reports**: every measurement follows Measured / Worse than expected / Decision / Next and is
  indexed in [`reports/README.md`](reports/README.md). **15/15 gate reports complete**, including
  [`reports/final_verification.md`](reports/final_verification.md) (final matrix + cleanup audit)
  and [`reports/release_review.md`](reports/release_review.md) (rollback drill, threat/design
  review, demo, release notes). Supporting reports: `image_audit.md`, `k8s_apply.md`,
  `ci_gates.md`, `heavy_ci.md`, `runbook_exercise.md`, `m4-audit_sample.md`.
- **Claims policy**: numbers may appear in README/docs only when backed by a committed report
  ([`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md)); local run counts/status are tracked in
  [`docs/STATUS.md`](docs/STATUS.md).

## Design docs and ADRs

Written spec-first; each design has a **Spec vs reality** section and each ADR records
alternatives, consequences and a revisit trigger. All designs 001–006 and ADRs 001–010 are
accepted/reviewed at M6-T10.

- Designs: [001 runtime](docs/design/001-runtime.md) ·
  [002 sandbox + workspace](docs/design/002-sandbox-workspace.md) ·
  [003 triggers/observability/recovery](docs/design/003-scheduler-observability-recovery.md) ·
  [004 MCP gateway/policy](docs/design/004-mcp-gateway-policy.md) ·
  [005 version diff + console](docs/design/005-version-diff-console.md) ·
  [006 delivery](docs/design/006-production-delivery.md).
- ADRs: [001 foundation stack](docs/adr/001-foundation-stack.md) ·
  [002 content-addressed workspace](docs/adr/002-content-addressed-workspace.md) ·
  [003 sandbox isolation](docs/adr/003-sandbox-isolation.md) ·
  [004 trigger identity/schedule](docs/adr/004-trigger-identity-and-schedule.md) ·
  [005 recovery fencing](docs/adr/005-recovery-fencing.md) ·
  [006 policy/approval](docs/adr/006-policy-and-approval.md) ·
  [007 observability](docs/adr/007-observability-standard.md) ·
  [008 diff semantics](docs/adr/008-diff-semantics.md) ·
  [009 console stack](docs/adr/009-console-stack.md) ·
  [010 deployment/CI](docs/adr/010-deployment-and-ci.md) — all accepted.
- Supporting docs: [architecture](docs/architecture.md) ·
  [design notes (Vietnamese)](docs/design_notes.md) · [case study](docs/case_study.md) ·
  [threat model](docs/THREAT_MODEL.md) · [runbook](docs/RUNBOOK.md) · [SLO](docs/SLO.md) ·
  [demo script](docs/DEMO_SCRIPT.md) · [bug log](docs/bug_log.md) ·
  [glossary](docs/GLOSSARY.md) · [docs map](docs/README.md).
- Per-milestone work logs: [M1](docs/sessions/M1.md) · [M2](docs/sessions/M2.md) ·
  [M3](docs/sessions/M3.md) · [M4](docs/sessions/M4.md) · [M5](docs/sessions/M5.md) ·
  [M6](docs/sessions/M6.md).

## Repository map

```text
src/agent_platform/
  domain/       state machine, errors, clock, retry math, fingerprint, models
  db/           SQLAlchemy models, PostgreSQL repository, in-memory adapter
  service/      RunService, schedules, queue adapter, retry scheduler, reaper, reconciler
  api/          FastAPI app factory + runs/schedules/webhooks/events/metrics/MCP/tool-calls/versions/fixtures/diffs routers
  worker/       worker lifecycle, runners, RQ job entrypoints + healthcheck
  sandbox/      contracts, Docker runner, bounded output store
  workspace/    manifest v1, content-addressed blob store, snapshot/restore, verify CLI
  scheduler/    DST-aware cron parser + advisory-lock scheduler loop
  observability/ OTel tracing, bounded Prometheus metrics, redacted JSON logs
  policy/       effects/reason codes/order, conditions, evaluator, versioned admin/evaluation, approvals
  model/        budgets/accounting, versioned pricing, providers, model gateway
  mcp/          registry, adapters (fake/stdio/RAG+SQL guard), gateway/envelope/redaction/caps, audit/history
  versions/     immutable version registry (canonical config hash, prompt/tool refs)
  fixtures/     fixture sets + vendored RAG golden v2 snapshot/subsets
  diff/         diff jobs/service, dedicated diffs worker, paired comparison rules
console/        React + TypeScript + Vite read-only console, Vitest, Playwright e2e, static nginx image
deploy/         k8s/ Kustomize manifests (kind/k3s), prometheus/ config
migrations/     Alembic env + 0001_initial .. 0010_m5_registry
tests/          unit/, api/, adversarial/, integration/
scripts/        smoke, load_test, seed_fixtures, seed_events, bench_event_query, chaos_*, audit_sample, model_cost_sample, workspace bench/profile, nightly_summary
docs/           designs, ADRs, milestones, threat model, runbook, SLO, demo script, sessions
reports/        measured reports + evidence index (see reports/README.md; local/ is git-ignored)
```

## Limitations and accepted risks

**Not production-ready.** This is a single-host, single-tenant reference platform with honest
gaps; accepted risks are also recorded in [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md),
[`reports/release_review.md`](reports/release_review.md) and [`docs/SLO.md`](docs/SLO.md).

- **Deployment:** compose is single-host, non-HA; there is no TLS, secret manager, backup
  schedule or managed database. Kubernetes was exercised on kind v0.31.0 single-node K8s v1.35.0
  only (k3s untested); kind PostgreSQL/Redis are dev-grade with an example Secret and workspace
  PVC `fsGroup` handling, not production templates. `make` targets were not run locally on
  Windows (no `make`); `task.ps1` exercised the same commands.
- **Identity and tenancy:** API token authentication is **not implemented**; the console's static
  token is forwarded, not enforced; the control plane assumes one trusted caller. The workspace
  store is passive (no authorization by run/hash) and the system is single-tenant. No formal
  penetration test or certification.
- **Execution semantics:** background work and side effects are at-least-once; fencing prevents
  stale terminal writes but does not make external side effects exactly-once. The compose smoke
  uses the inert `EchoRunner`; the sandbox runner is verified by integration tests only. One
  unreproduced 60 s queued-run delay was observed during the runbook exercise (recorded, not
  root-caused).
- **Supply chain:** base images are digest-pinned and npm uses a lock file, but Python
  dependencies use bounded version ranges without a hash lock; there is no CVE scan, SBOM or
  automated digest-update bot.
- **Measured limits:** workspace benchmark speedup target (>=40–60%) was **not met** (no speedup
  claim); POST `/runs` p95 missed its target; backup/restore was tested on small/empty local
  data, not production sizes; cold base-image pull timing was not measured; some SLO production
  targets (real-provider spend, long-running availability/telemetry/queue age) are explicitly
  `unmeasured`; the real diff is N=1 model/threshold change with single-sample latency and no
  answer-quality metric; Playwright e2e uses a deterministic mock API; accessibility has manual
  checklist gaps and no committed screenshots; nightly heavy evidence is informational, not a
  PR merge gate.
- **Explicitly not claimed:** production readiness, high availability, exactly-once execution,
  multi-tenant isolation, security certification, or performance beyond what a committed report
  measured.

## Contributing

Local setup, test layers, commit style and review expectations are in
[`CONTRIBUTING.md`](CONTRIBUTING.md). Security reports and the current trust model are in
[`SECURITY.md`](SECURITY.md) and [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md).

## License

MIT — see [LICENSE](LICENSE).
