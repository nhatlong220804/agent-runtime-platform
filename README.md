# Agent Runtime Platform

[![ci](https://github.com/nhatlong220804/agent-runtime-platform/actions/workflows/ci.yml/badge.svg)](https://github.com/nhatlong220804/agent-runtime-platform/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.12%2B-3776AB)
![license](https://img.shields.io/badge/license-MIT-green)

Durable, sandboxed runtime for AI agents: an idempotent run API, PostgreSQL state, Redis/RQ
dispatch, a Docker sandbox with isolation controls, a deterministic workspace manifest, triggers,
crash recovery, observability, and M4 tool governance (registry, adapters and the first gateway
call path). Version diffing and a read-only web console are delivered in M5 (complete).

> Status: **M1 complete; M2 complete - gate passed (2026-12-20); M3 complete - gate passed 8/8
> (2026-12-20); M4 complete - gate passed 7/7 (M4-T01..T17 complete); M5 complete - gate passed 8/8 (M5-T01..T13 complete); M6 in progress (M6-T01..T06 complete).** M2 delivers the sandbox runner + isolation controls, bounded output,
> SIGTERM→grace→SIGKILL, workspace manifest v1, content-addressed blob store + fail-closed
> restore, fixtures, optimisation candidates + profile-driven path fix, full 20k–50k benchmark
> report, and `RUNNER=sandbox` worker/API wiring with workspace restore before / snapshot after
> (manifest ref in the run output). M3-T01 adds the trigger identity migration
> (`runs.trigger_key` partial unique index, `runs.schedule_id` FK, `schedules` table) verified
> with upgrade/downgrade + unique-constraint tests on PostgreSQL 16; M3-T02 adds the PostgreSQL
> advisory-lock scheduler loop (cron slot math, deterministic trigger key, one run per slot,
> overdue no-burst, worker role flag); M3-T03 makes cron slot math DST-aware (fall-back repeated
> hour = two runs, spring-forward skipped hour = zero runs + warning) and logs missed-slot
> warnings; M3-T04 adds the signed webhook trigger (`POST /webhooks/{source}`, HMAC-SHA256,
> ±300 s skew, constant-time compare, delivery-id/body-hash dedupe, 201/200/401/404/409);
> M3-T05 adds `/schedules` CRUD (cron/timezone/input validation, next_run_at recompute) and
> `POST /runs?trigger_type=chat` with an agent-scoped hashed trigger key; M3-T06 adds cursor
> event history (`after_seq`) and the SSE stream (replay from `Last-Event-ID`, 300 ms poll,
> `: ping` heartbeat, closes on terminal); M3-T07 adds lease columns, token-minting claim and
> token-guarded heartbeat/completion (5 s heartbeat / 30 s TTL); M3-T08 adds the lease-expiry
> reaper (backoff/fail/cancel branches, guarded no-double-recovery); M3-T09 logs
> `stale_worker_rejected` for zombie attempts with no terminal event (two-worker PG test);
> M3-T10 adds the OTel span tree (`run.create` → `queue.enqueue` → `worker.claim` →
> `sandbox.execute` → `worker.complete`), `traceparent` through RQ job metadata and `runs.trace_id`;
> M3-T11 adds low-cardinality Prometheus metrics, `/metrics` and request-latency middleware
> (forbidden `run_id`/`attempt` labels, bounded line count); M3-T12 adds redacted JSON logs and
> scripted event-taxonomy checks, with `reports/m3-observability.md` complete; M3-T13 adds the
> load harness + 30/50 concurrent `reports/load_test.md` (0 errors; GET p95 met; POST p95 missed
> target) and fixes an SSE terminal-drain race (BUG-017); M3-T14 adds 100k-event seed/query
> benchmarks + EXPLAIN plans (`reports/event_query.md`: all p95 6.9–11.6 ms < 200 ms met, index
> scans confirmed); M3-T15 adds the chaos worker-kill/zombie harness, short-TTL RetryScheduler
> lock failover and delayed-retry ceiling fix (BUG-018/019); M3-T16 adds Redis restart
> reconciliation (`Reconciler`, 5 s tick / 30 s age) and the resilience chaos harness (Redis
> crash restart reconciled all 4 lost jobs once in 26.451 s, duplicate scheduler one cron run
> +200.7 ms, DB outage readiness 503/200 recovery 0.444 s, poison failed at attempt 2), completing
> `reports/chaos.md` (worker-kill recovery 40.565 s, zombie 40.350 s, both < 60 s target; zombie
> immunity asserted). M3-T17 accepts ADR 004/005/007, fills Spec vs reality with the recorded
> limitations and passes the M3 gate 8/8. M4-T01 locks the deterministic 10-stage policy order,
> reason codes, approval states/transitions, tool-call statuses and run-budget fields in
> `policy/enums.py` with unit tests; M4-T02 adds migration `0005_m4_registry` for `mcp_servers`,
> `tool_definitions` and `policy_rules` (upgrade/downgrade clean, unique tool version, policy
> effect check). M4-T03 adds the MCP registry API (`POST/GET /mcp/servers`, discover, health ping,
> `GET /tools`) with JSON-schema capture, canonical schema hash, idempotent discovery and health
> states; M4-T04 adds the `ToolAdapter` protocol, deterministic `FakeToolAdapter` and real
> `StdioMcpAdapter` on pinned `mcp==2.4.0` (verified against a real MCP stdio fixture server);
> M4-T05 adds the `POST /tool-calls` gateway path with migration `0006_m4_tool_calls`
> (`tool_calls`/`audit_events`), argument schema/size validation, ownership/replay fencing,
> allow/default-deny policy, basic envelope and audit persistence; M4-T06 adds result envelope
> validation, recursive secret/PII redaction, 256 KiB raw / 32 KiB model caps with
> `truncated=true` and compact summary persistence (never raw); M4-T07 adds deterministic rule
> matching (priority, deny > require_approval > allow ties, validated conditions), versioned
> `POST/PATCH /policies` supersede semantics and fail-closed `policy_unavailable` denials on
> policy lookup or evaluation errors; M4-T08 adds approval rows (`approvals` table,
> `tool_calls.approval_id`), `blocked` run suspension with released lease and
> `approval.requested` event, pending approval creation with `awaiting_approval` tool call and
> 202 response (no provider call; guarded-suspend races fail closed stale); M4-T09 adds
> `GET /approvals` and `POST /approvals/{id}/decide` with idempotent repeats, 409
> `decision_conflict`/`approval_expired`/`approval_stale`, lazy pending sweep, `approval.decide`
> audit rows and an atomic one-time `used_at` consume guard; M4-T10 adds persisted `runs.state`
> step cursor, an approve-enqueued resume job that re-enters the same `attempt_token`
> (`run.resumed`) and executes the approved tool once at the saved step, with duplicate resume
> jobs skipped; M4-T11 adds `run_budgets`/`model_calls` migration, versioned pricing config,
> pre-check tokens/cost, exact atomic post-accounting with overrun increments and
> `tokens_unknown` cost NULL (never zero); M4-T12 adds the model gateway wrapper (fake and
> OpenAI-compatible HTTP providers, pre-check input/output/cost limits, pre/post
> `budget_exceeded` outcomes, `tokens_unknown`/safe `provider_error`, overrun accounting) and
> `GET /runs/{id}/budget`. M4-T13 adds `RagToolAdapter` for `search_policy` and read-only
> `query_sql` through the gateway (schema limits, 512-char query/1-10 k, 5 s search
> deadline, 2048-char SQL, allowlisted tables, 200-row clamp, 3 s statement deadline,
> `mode=ro` + authorizer SQL guard adapted from `mcp-sql-agent`) plus gateway per-tool
> timeout enforcement (default 10 s; 5 s/3 s). M4-T14 adds tool-call history
> (`GET /runs/{id}/tool-calls`, policy rule/latency/compact summary, no raw output) and the
> sanitised audit query (`GET /audit?run_id=`, read-time redaction with actor/run/attempt/
> tool/version/decision/reason), plus `scripts/audit_sample.py` and the supporting
> `reports/m4-audit_sample.md`. M4-T15 adds the full 18-row adversarial matrix as named tests
> (`tests/adversarial/`), per-`(run, tool)` rate limiting (`TOOL_MAX_CALLS_PER_RUN=20`,
> `rate_limited` denied before invoke, `budget_exceeded` tool call, no queue storm) and the
> complete `reports/policy_adversarial.md` (18/18 expected vs actual, p50 0.0162 ms / p95
> 0.0200 ms policy decision latency, fail-closed proof, audit completeness). M4-T16 adds the
> real `search_policy` prompt-injection scenario: injected document text stays untrusted data,
> policy/approvals/events/queue stay unchanged, follow-on `query_sql` is denied before
> invocation and the SQLite DB is untouched. M4-T17 completes `reports/model_cost.md` (8
> deterministic fake scenarios: pre-check refusals with 0 provider calls, post overruns
> `overruns=1` with text withheld, missing/partial usage `tokens_unknown=true` and cost NULL;
> no paid API call), accepts ADR 006, fills design 004 Spec vs reality and closes the M4 gate
> 7/7; reports 10/15. M5 builds version diff + read-only console: M5-T01 adds migration
> `0010_m5_registry` (`agents`, immutable `agent_versions` via PG trigger, `fixture_sets`,
> `fixtures`, `diff_jobs`, `diff_items`, nullable `runs.agent_version_id` FK), M5-T02 adds
> the version registry API (`POST/GET /agents/{name}/versions`, `GET /agent-versions/{id}`,
> canonical `config_hash`, content-addressed `prompt_ref`, M4 tool-definition refs, 409
> duplicate, 404 unknown), M5-T03 adds fixture sets from the RAG golden v2 snapshot
> (150 questions, canonical content hash, deterministic subsets, paginated items, seed
> script), M5-T04 adds the async diff job API + dedicated `diffs` worker (controlled
> base/candidate run sets, bounded concurrency/wait, queued->running->succeeded/failed) and
> M5-T05 adds paired comparison (six outcome classes, outcome/new-failure/fixed-failure/
> latency/cost flags with explanation codes, inclusive latency threshold max(50 ms, 20% of
> base) on completed pairs, uncontrolled suppression, unknown cost/tokens stay null and sums
> become null, explicit `invalid_outcome` exclusions), and M5-T06 exposes persisted
> provenance/exclusions/regressions/fixed-failures in `GET /diffs/{id}` plus paginated
> `GET /diffs/{id}/items?flag=` and single-item lookup by fixture id/name, and M5-T07
> scaffolds the static React + TypeScript + Vite console (`console/`) with a typed API
> client, layout shell routes `/runs`, `/runs/:id`, `/diffs`, `/diffs/:id` and runtime
> `/config.js` API base/token config, and M5-T08 adds the `/runs` list view (validated
> `trigger_type` filter on `GET /runs`, URL-synced status/agent/trigger filters,
> pagination, text+glyph status badges, distinct loading/empty/error states with retry,
> story-like fixtures, 25 Vitest tests and a 5-test Playwright e2e list run against a
> deterministic mock-API/static harness in CI), and M5-T09 adds `/runs/:runId` detail (run
> summary with status badge, failure class, trace id and UTC timestamps; full event
> history fetched with `after_seq` cursor pagination, deduped and sorted strictly by `seq`;
> compact tool-call table with policy/latency/output bytes/error and no raw results/args/
> run output; independent loading/empty/error+Retry sections so partial failures keep the
> summary and tool calls; `Back to runs` and keyboard operability; 8 more Vitest = 33 and
> 4 more Playwright = 9), and M5-T10 adds the diff views: `/diffs` with available
> versions/fixture sets/recent diffs and a validated create form posting `POST /diffs` then
> navigating to `/diffs/:diffId`; `/diffs/:diffId` with pending auto-poll/refresh, failed
> error-code state, provenance, summary (null as `—`, never zero), regressions, separate
> fixed failures, exclusions, flag-filtered paginated items and per-case explanation with
> run links/tokens/flags/codes; 12 more Vitest = 45 and 3 more Playwright = 12), and
> M5-T11 completes the accessibility pass (`@axe-core/playwright` WCAG 2 A/AA + 2.1 A/AA
> scans: 0 violations on all views/states and dark scheme; keyboard focus-order and
> operability e2e; status badges label+glyph not colour-only; manual checklist
> `console/A11Y_CHECKLIST.md`; 10 accessibility tests, 22 Playwright total); M5-T12
> adds the thin `rag-banking-assistant` workload runner (`RUNNER=rag`, real sibling RAG
> answerer, strict version settings, cached index, `answered`/`refused` outcomes) and the
> preregistered real two-version diff on the full 150-question golden set (baseline
> `min_overlap=0.3` vs candidate `0.95`): 150/150 compared, 0 excluded, 44
> `outcome_changed` (answered 120 -> 76), 30 unanswerable refused both sides, 0
> new/fixed failures, 1 `latency_regression` (single pair), cost/tokens null with 150
> unknown; 33 more Python tests = 616 non-integration (611 passed, 5 Windows skips) and
> 86 integration; M5-T13 adds the static console service (`console/Dockerfile`
> multi-stage Node 22 build -> unprivileged nginx 101 :8080, runtime `/config.js` from
> `CONSOLE_API_BASE_URL`/`CONSOLE_API_TOKEN`, SPA fallback, same-origin `/api/` proxy,
> security headers, `/healthz`, `console/scripts/check-bundle.mjs` bundle scan 0 findings),
> the compose `console` service on `8088:8080`, and console checks in `scripts/smoke.py` +
> CI `compose-smoke`; completes `reports/version_diff.md` and `reports/console_e2e.md`
> (45 Vitest, 22 Playwright incl. 10 axe/keyboard tests, 0 violations; bundle scan clean;
> local compose smoke `console smoke: ok`), accepts ADR 008/009, fills design 005 Spec vs
> reality, and closes the M5 gate 8/8 (3 more Python tests = 619 non-integration, 614
> passed + 5 Windows skips). M6-T01 adds the final compose: healthchecks for
> postgres/redis/api (`/health/ready`)/console (`127.0.0.1:8080/healthz`)/worker and
> diff-worker (RQ queue registration via `agent_platform.worker.healthcheck`), one-shot
> `migrate` job, opt-in `prometheus` profile scraping `api:8000/metrics`, named volumes
> `pgdata`/`redisdata` (Redis AOF)/`workspace` (`STORE_DIR=/data/workspace`)/`prometheusdata`,
> and `restart: unless-stopped`; clean start no-cache rebuild 25.7 s + start to all six
> services healthy 18.7 s + smoke 0.8 s = 45.3 s (<= 10 min, base images warm; cached
> 23.1 s + 0.8 s); report `reports/clean_start.md` complete; 6 more tests = 625
> non-integration (620 passed, 5 Windows skips). M6-T02 audits images: two-stage `Dockerfile`
> (`builder` venv -> `runtime`, `USER 10001:10001`), console Node 22 build ->
> `nginx-unprivileged` `USER 101:101`, all Dockerfile and compose base images pinned
> `@sha256:`, `.dockerignore` excludes `.env`/console/deploy/node_modules, `docker history`
> 0 secret hits across 21/34 entries, app image 11 layers/~353 MB and console 13
> layers/~74.6 MB; supporting `reports/image_audit.md`; 4 more tests = 629 non-integration
> (624 passed, 5 Windows skips). M6-T03/T04 add `deploy/k8s/` Kustomize manifests (namespace,
> ConfigMap, example-generated Secret, postgres/redis StatefulSets with PVCs/probes/resources,
> one-shot `migrate` Job waiting for Postgres then `alembic upgrade head`, api/worker/diff-worker
> Deployments with wait-for-migration initContainers, read-only rootfs, non-root uid 10001, RQ
> `HEALTHCHECK_QUEUE` probes, console NodePort) and verified them on kind v0.31.0 single node
> K8s v1.35.0: apply -> steady state 30.6 s, 0 restarts, migrate 1/1, 3 PVCs Bound, smoke exit 0
> + console proxy 200 (`reports/k8s_apply.md` supporting); 5 more tests = 634 non-integration
> (629 passed, 5 Windows skips); k3s untested. M6-T05 finalizes G1-G5 PR gates in
> `.github/workflows/ci.yml`: read-only token permissions, concurrency cancel-in-progress,
> job timeouts (20/25/20/10 min), JUnit skip guard failing any skipped Linux unit test, new
> explicit G5 `fast-regression` job over 8 deterministic snapshot/policy/diff test files
> (local 103 passed + 1 Windows skip, ~3.6 s; `reports/ci_gates.md` supporting); 5 more tests
> = 639 non-integration (634 passed, 5 Windows skips). M6-T06 adds
> `.github/workflows/nightly.yml` (cron + dispatch: full 20k/50k workspace benchmark, load
> 30/50, chaos worker kill/zombie + Redis/DB/poison, Playwright e2e, artifact markdown
> summary) and `release.yml` (tag `v*` + dispatch: tagged app/console images + SHA256SUMS +
> release notes from verification matrix + GitHub release on tag push); dispatch run
> `51566753118` all 5 jobs green (benchmark 6/6 combos restores verified, load 0 errors,
> chaos all pass incl. AOF Redis preserving 4 jobs, Playwright 22 pass, 9 artifact files,
> ~25.5 min; `reports/heavy_ci.md`), release dry-run `51563984567` built image tarballs +
> notes without creating a release (first tag release at M6-T13); 7 more tests = 646
> non-integration (641 passed, 5 Windows skips). M6-T07 fills `docs/SLO.md` S-01..S-10 from
> reports: S-03 `POST /runs` p95 469.31/695.40 ms **missed** target kept visible; S-08
> real-provider spend, production availability/telemetry/queue age explicitly `unmeasured`;
> 2 more tests = 648 non-integration (643 passed, 5 Windows skips). M6-T08 exercises
> `docs/RUNBOOK.md` (health/smoke, backlog restart 2.75 s, DB/Redis outage recovery, pg_dump
> + workspace backup/restore verified, kind re-apply 51.9 s 0 restarts uid 10001 write),
> adds `agent_platform.workspace.verify` CLI + 2 tests, compose `workspace-init` and K8s
> `fsGroup: 10001` workspace permission fixes, and corrects runbook commands/API-token
> overclaim (BUG-023/024; supporting `reports/runbook_exercise.md`; 2 more tests = 650
> non-integration, 645 passed, 5 Windows skips). M6-T09 drills rollback: `APP_TAG` compose
> image tags + `.\task.ps1 rollback -Tag` (make target added), rc.2→rc.1 ready in 7.91 s with
> `runs=1, run_events=4` and last run id unchanged, rc.1 smoke succeeded (`2,8`), rc.2 redeploy
> in 15.27 s with history unchanged; `.gitattributes` pins `*.sh` LF after a Windows CRLF
> checkout broke the rc.1 console image (BUG-025; `reports/release_review.md` §1; 2 more tests
> = 652 non-integration, 647 passed, 5 Windows skips). M6-T10 reviews `docs/THREAT_MODEL.md`:
> 28/28 threats final (24 mitigated test/design, 4 accepted with reasons) and all
> designs/ADRs accepted with Spec vs reality filled (ADR 010 accepted; design 006 §10), accepted
> risks listed in README limitations (`reports/release_review.md` §2-3; 2 doc-validation tests
> = 654 non-integration, 649 passed, 5 Windows skips). M6 is in progress (10/13 tasks) and is
> not done yet.
> Every number below is measured and links to the report that produced it; see
> [`docs/STATUS.md`](docs/STATUS.md) for the live progress board.

**Reviewer fast path:**
[Plain-language overview](#plain-language-overview) ·
[Architecture](docs/architecture.md) ·
[Design notes (Vietnamese)](docs/design_notes.md) ·
[Case study](docs/case_study.md) ·
[Design docs](docs/design/001-runtime.md) ·
[ADRs](docs/adr) ·
[Reports index](reports/README.md) ·
[Bug log](docs/bug_log.md) ·
[Runbook](docs/RUNBOOK.md) ·
[Changelog](CHANGELOG.md)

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

## What this demonstrates

- **Durable run control plane, not a notebook**: FastAPI + PostgreSQL 16 + Redis 7/RQ, with a
  state machine (`queued → running → succeeded / failed / timed_out / cancelled`, transient retry
  back to `queued`) and guarded updates on `(status, row_version)`.
- **Idempotency defined, not assumed**: `Idempotency-Key` scoped by `agent_name` plus a canonical
  SHA-256 request fingerprint over agent name/version, input, timeout and attempts; 201 new, 200
  identical replay without re-enqueue, 409 conflict; a concurrent-create test runs on real
  PostgreSQL.
- **A real sandbox boundary**: one Docker container per attempt as uid 10001 with `--cap-drop ALL`,
  `no-new-privileges`, read-only rootfs, network `none`, pids/memory/CPU/wall limits, and `/work`
  as a per-attempt bind mount of a dedicated workspace dir under `STORE_DIR/tmp/ws-*` (the only
  host path exposed); the agent container never sees the Docker socket — asserted from live
  `docker inspect`.
- **Outcome mapping with one terminal writer**: exit 0 → `succeeded`; non-zero → failed
  `sandbox_exit_nonzero`; timeout → `timed_out`; OOM → failed `sandbox_oom`; missing image → failed
  `sandbox_image_missing`; daemon outage → transient retry. The worker keeps the single-terminal
  invariant.
- **Bounded output and timeouts**: stdout/stderr are drained and capped at `output_bytes` with
  stored refs and truncation flags; wall-clock expiry sends SIGTERM, waits a grace period, then
  SIGKILLs a trap-ignoring container.
- **Spec-first evidence**: design docs, 10 ADRs with rejected alternatives, per-milestone plans,
  a claims register that blocks unmeasured numbers, and reports that record what was worse than
  expected and what remains unverified.
- **Honest limitations**: M1–M3 are complete and verified; M4 is complete - gate passed 7/7
  (registry, adapters, gateway, result caps/redaction, policy, approvals/resume, budgets,
  model gateway, RAG workload tools with SQL guard reuse, sanitised history/audit query
  with an audit sample, full 18/18 adversarial matrix, per-`(run, tool)` rate limit, real
  `search_policy` prompt-injection scenario, deterministic fake cost report in
  `reports/model_cost.md`; paid real-provider cost was not measured). M5 version diff +
  read-only console is complete (gate 8/8: registry migration, version API, fixture sets,
  async diff worker/API, paired comparison rules, diff detail/paginated items API, console
  scaffold, runs list view + Playwright e2e list, run detail view + e2e timeline order, diff
  views + e2e diff flow, accessibility pass, real two-version RAG diff with 44 outcome
  regressions and all 150 cost/token pairs unknown, static console service in compose
  smoke, reports `version_diff.md`/`console_e2e.md`, ADR 008/009 accepted; known limitations:
  small N/one model/one threshold change, no answer-quality metric, single-sample latency,
  mock-API Playwright e2e, no committed screenshots, manual a11y gaps, no JS bundle budget).
  M6 is in progress (M6-T01 final compose: healthchecks for every long-running service,
  migrate job, optional Prometheus profile, Redis AOF/workspace/Prometheus named volumes;
  clean start 45.3 s no-cache with base images warm, see `reports/clean_start.md`; compose
  smoke still uses the inert `EchoRunner`; M6-T02 multi-stage non-root digest-pinned images
  with clean `docker history`, see `reports/image_audit.md`; M6-T03/T04 K8s manifests applied
  on kind v0.31.0 single node K8s v1.35.0 (0 restarts, migrate 1/1, smoke ok; k3s untested;
  worker still EchoRunner, dev example Secret), see `reports/k8s_apply.md`; M6-T05 G1-G5 PR
  gates finalized (skip guard, timeouts, concurrency, G5 fast-regression), see
  `reports/ci_gates.md`; M6-T06 G6 nightly/dispatch run green with artifacts/summary and G7
  release workflow dry-run green (tag release creation at M6-T13), see `reports/heavy_ci.md`;
  M6-T07 `docs/SLO.md` measured/unmeasured labels with missed POST p95 kept; M6-T08
  `docs/RUNBOOK.md` §1-8/11-14 exercised (backlog restart, DB/Redis outage, pg_dump and
  workspace backup/restore, kind re-apply; workspace `workspace-init`/fsGroup fixes and
  `agent_platform.workspace.verify` CLI), see `reports/runbook_exercise.md`; M6-T09 rollback
  drill rc.2→rc.1 ready 7.91 s with history `1,4,last id` unchanged, rc.1 smoke ok (`2,8`),
  rc.2 redeployed 15.27 s history unchanged (`APP_TAG` image tags, task/make rollback targets,
  `.gitattributes` LF fix BUG-025), see `reports/release_review.md` §1; M6-T10 threat/design
  review: TH-01..TH-28 all final (24 mitigated, 4 accepted with reasons), ADRs 001-010 and
  designs 001-006 accepted, design 006 §10 Spec vs reality filled, accepted risks in README
  limitations (`reports/release_review.md` §2-3); docs, demo and release tag remain). See
  [`docs/STATUS.md`](docs/STATUS.md) and
  report limitations; nothing here is production-ready.

## Results at a glance

Measured on a Windows 11 host (Docker Desktop 4.103.0 / Engine 29.10.2, WSL2, cgroup v2) and on
GitHub Actions `ubuntu-latest` unless noted. Details: [`reports/m1-verification.md`](reports/m1-verification.md),
[`reports/m2-environment.md`](reports/m2-environment.md), [`reports/sandbox_security.md`](reports/sandbox_security.md).

| Area | Measured | Evidence |
|---|---|---|
| M1 unit + API tests | **80 passed** (0 failed, 0 skipped); `ruff check` clean | [`reports/m1-verification.md`](reports/m1-verification.md) |
| M1 PostgreSQL + Redis integration | **12 passed** against `postgres:16` + `redis:7` service containers | CI `integration` job; [`reports/m1-verification.md`](reports/m1-verification.md) |
| M1 compose smoke | migrate → `/health/ready` → create 201 → replay 200 → real RQ worker completes → ordered events ending `run.succeeded` | CI `compose-smoke` + local run in [`reports/m1-verification.md`](reports/m1-verification.md) §1a |
| M2 sandbox Docker integration | **17 passed** (fact mapping, `docker inspect` isolation controls, bounded output, SIGTERM/grace/SIGKILL) | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| M2 workspace manifest v1 | **34 passed**, 1 skipped locally (Windows symlink permission; CI Linux runs it); canonical JSON determinism, path/symlink rules, schema rejection | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| M2 workspace blob store + restore | **21 new tests** (content addressing, atomic writes, concurrent put, byte-equivalent roundtrip, corrupt/missing blob fail-closed, unsafe manifest/destination rejection) | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| M2 restore fixture/property suite | **23 cases** (20 passed, 3 skipped locally on Windows-only skips; duplicated content, empty files/dirs, Unicode/spaces/long names, 5 MiB file, seeded random trees, symlink escape, traversal/absolute entries, stale attempt guard, failure cleanup, concurrent snapshot/restore) | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| M2-T09 optimisation candidates + pilot | 1,500 files / 30% dupes / 3 reps, all restores verified byte-equivalent: cold `dedup_seq` 1,999/5,541 ms and `dedup_parallel` 988/3,412 ms (snapshot/restore p50) slower than `copy` 710/656 ms and `tar` 126/428 ms; `incremental_warm` snapshot 437 ms beats copy but not tar — **no speedup claim yet**, full 20k–50k matrix pending | [`reports/snapshot_benchmark.md`](reports/snapshot_benchmark.md) |
| M2-T11 profiling | cProfile + py-spy (20k files / 30% dupes, Linux container): found pathlib/repeated-mkdir hotspots; after fix cProfile snapshot 3.79→1.84 s (2.06x), restore 3.42→1.69 s (2.03x); hashing 4.2%/9.4%; packing excluded from profile evidence | [`reports/snapshot_benchmark.md`](reports/snapshot_benchmark.md) |
| M2 sandbox runner + workspace integration (M2-T13) | **21 Docker integration tests** (controls, mapping, bounded output, signals, workspace restore/snapshot + escaping-symlink rejection); `RUNNER=sandbox` worker/API wiring; M1 PG/Redis lifecycle suite runs under `RUNNER=sandbox` in CI | [`reports/sandbox_security.md`](reports/sandbox_security.md) |
| Non-integration test suite (current) | **654 collected** (649 passed, 5 skipped locally for Windows symlink/POSIX-mode checks; CI Linux runs them) | `pytest -m "not integration"`; [`docs/STATUS.md`](docs/STATUS.md) |
| Integration test suite (current) | **86 passed** locally/CI (`RUNNER=sandbox` step included); current M4 registry/gateway/policy/approval/resume/budget/model-gateway/workload-tools/history-audit/adversarial-concurrency + M5 migration/immutability/version-registry/fixture-set/diff-job enriched-item + persisted diff-exclusion tests included | `pytest -m integration`; [`docs/STATUS.md`](docs/STATUS.md) |
| Real two-version RAG diff (M5-T12) | **diff `3628da47...`**: 150/150 compared, 0 excluded, 44 `outcome_changed` (answered 120 -> 76), 30 unanswerable refused both sides, 0 new/fixed failures, 1 `latency_regression` (single sample, no significance claim), cost/tokens null with 150 unknown; ~48.6 s (script 49.4 s); preregistered baseline vs `min_overlap=0.95` | `scripts/run_real_version_diff.py`; raw `reports/local/version_diff.json`; [`reports/version_diff.md`](reports/version_diff.md) complete |
| Console gates (current) | **45 Vitest tests passed** + **22 Playwright e2e passed** (incl. 10 accessibility tests: axe WCAG A/AA 0 violations light/dark, keyboard focus/operability, non-colour status cues; checklist `console/A11Y_CHECKLIST.md`); ESLint clean; `tsc --noEmit` clean; production build green (`dist` JS 309.53 kB / 93.67 kB gzip; CSS 7.77 kB); bundle scan 0 secret/HTML findings; static console service in compose smoke (`8088:8080`, unprivileged nginx, runtime `/config.js`, same-origin `/api/` proxy) | `cd console && npm run lint && npm run typecheck && npm test && npm run build && npm run e2e`; CI `lint-test`; compose `console` + `scripts/smoke.py`; [`reports/console_e2e.md`](reports/console_e2e.md) |
| Clean start (M6-T01) | **45.3 s** fresh no-cache rebuild (25.7 s) + start to all 6 services healthy (18.7 s) + smoke (0.8 s); <= 10 min target met (base images cached); cached start 23.1 s + smoke 0.8 s; migrate exit 0; Prometheus profile target up | [`reports/clean_start.md`](reports/clean_start.md) |
| Image audit (M6-T02) | App image multi-stage `USER 10001:10001` (`id -u` 10001, 11 layers, ~353 MB); console `USER 101:101` (`id -u` 101, 13 layers, ~74.6 MB); all bases pinned `@sha256:`; `docker history` **0** secret hits (21/34 entries) | [`reports/image_audit.md`](reports/image_audit.md) |
| Kubernetes (M6-T03/T04) | `deploy/k8s/` Kustomize (`kubectl apply -k`): kind v0.31.0 single-node K8s v1.35.0 apply -> steady state **30.6 s**, **0 restarts**, migrate Job **1/1**, 3 PVCs Bound, smoke exit 0, console proxy 200; probes + requests/limits + non-root/read-only rootfs (console not read-only); k3s untested | [`reports/k8s_apply.md`](reports/k8s_apply.md) |
| RUNBOOK exercise (M6-T08) | `docs/RUNBOOK.md` §1-8/11-14 verified: health/smoke/Prometheus target up; backlog restart 2.75 s; DB outage 503 3.97 s/recover 0.03 s; Redis 3.99 s/0.02 s; pg_dump 0.25 s/restore 0.51 s counts match; workspace backup 0.20 s/restore 0.18 s verify ok; kind re-apply 51.9 s 0 restarts uid 10001 write; fixed workspace volume permissions + verify CLI | [`reports/runbook_exercise.md`](reports/runbook_exercise.md) |
| Rollback drill (M6-T09) | `APP_TAG` compose image tags + `task.ps1`/Makefile `rollback`; rc.2→rc.1 ready 7.91 s, readiness 200, history `runs=1, run_events=4, alembic=1` + last id unchanged, rc.1 smoke ok (`2,8`), rc.2 redeploy 15.27 s history unchanged; verify CLI absent on rc.1/present on rc.2; `.gitattributes` `*.sh text eol=lf` (BUG-025) | [`reports/release_review.md`](reports/release_review.md) |
| Threat/design review (M6-T10) | `docs/THREAT_MODEL.md` 28/28 final (24 mitigated, 4 accepted with reasons: TH-10/11/24/26); all ADRs 001-010 + designs 001-006 accepted with Spec vs reality; ADR 010 accepted; design 006 §10 filled; accepted risks in README limitations; 2 doc-validation tests | [`reports/release_review.md`](reports/release_review.md) |
| SLO labels (M6-T07) | `docs/SLO.md` S-01..S-10 all measured or explicit `unmeasured`; S-03 POST p95 469.31/695.40 ms missed target kept; S-02/S-05/S-06/S-07/S-09/S-10 measured from reports | [`docs/SLO.md`](docs/SLO.md) |
| Heavy CI G6/G7 (M6-T06) | `.github/workflows/nightly.yml` (5 jobs, run `51566753118` **success**, ~25.5 min, 9 artifact files + summary): benchmark 6/6 combos all restores verified; load 30/50 0 errors, POST p95 320.4/543.1 ms, GET p95 9.9-14.8 ms; chaos all pass (worker kill 40.074 s, zombie 40.43 s, AOF Redis preserved 4 jobs attempt 1 once, duplicate scheduler, DB outage, poison); Playwright 22 pass. `.github/workflows/release.yml`: dispatch dry-run `51563984567` **success** (tagged image tarballs ~80.2/21.1 MB + `SHA256SUMS` + notes, no release created; tag `v*` release creation at M6-T13) | [`reports/heavy_ci.md`](reports/heavy_ci.md) |
| CI gates G1-G5 (M6-T05) | Explicit `lint-test` (G1/G3 + Linux skip guard), `integration` (G2 PG16/Redis7 + sandbox subset), `compose-smoke` (G4 + always teardown), `fast-regression` (G5 8-file snapshot/policy/diff subset, local **103 passed + 1 Windows skip in ~3.6 s**, 10 min timeout); read-only permissions, concurrency cancel-in-progress; G6/G7 remain M6-T06 | [`reports/ci_gates.md`](reports/ci_gates.md) |
| Snapshot/restore benchmark (full matrix) | 20k/50k × dupes 0/30/70%, 5 reps, Linux container: `tar` fastest baseline; `incremental_warm` snapshot ~31–35% faster than copy but slower than tar; cold CAS/restore and parallel threads slower; dedup stored bytes = unique (70.5% less than copy at 70% dupes/50k); >=40–60% target **not met** — no speedup claim | [`reports/snapshot_benchmark.md`](reports/snapshot_benchmark.md) |

## Architecture

```mermaid
flowchart LR
  Client[API client] --> API[FastAPI control plane<br/>runs · schedules · webhooks · chat · MCP registry · tool calls]
  API --> PG[(PostgreSQL 16<br/>runs, run_events, schedules, M4 tables)]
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
  Sandbox --> Store[(Store<br/>bounded outputs · manifest v1 · CAS)]
  API --> OBS[Event history + SSE<br/>traces · metrics · JSON logs]
  subgraph M4[M4 complete - gate 7/7]
    Gateway[MCP registry + adapters + POST /tool-calls + model gateway<br/>policy + approvals/resume + budgets + RAG tools (search_policy/query_sql) + adversarial matrix/rate limit + model cost/report implemented; M4 gate 7/7]
  end
  Work -.-> Gateway
  subgraph M5[M5 complete - gate 8/8]
    Console[React console static SPA<br/>nginx :8088 - same-origin /api proxy<br/>runs list/detail + diff views]
    Diff[Version diff engine<br/>immutable versions + fixture sets<br/>diff worker + paired comparison]
  end
  subgraph Planned[M6 planned]
    Ops[Delivery<br/>compose audit, K8s, SLO, runbook, rollback drill, release evidence]
  end
  Console --> API
  API --> Diff
  Diff --> PG
```

Solid boxes are implemented and tested today; the `M4 complete` and `M5 complete` groups are
verified (gates 7/7 and 8/8), and the `M6 planned` group is designed in
[`docs/design/`](docs/design) and tracked in
[`ROADMAP.md`](ROADMAP.md). More
detail: [`docs/architecture.md`](docs/architecture.md).

Supplementary editorial diagram (Diagram Design HTML + SVG; the Mermaid above stays the living
source): [open HTML](docs/diagrams/architecture-overview.html) ·
[SVG](docs/diagrams/architecture-overview.svg). Source notes and checks:
[`docs/diagrams/README.md`](docs/diagrams/README.md).

![Agent Runtime Platform architecture overview](docs/diagrams/architecture-overview.svg)

Key decisions (see [ADRs](docs/adr)): PostgreSQL is the authoritative run state and Redis/RQ only
carries run ids; every transition is a guarded update so a stale writer affects zero rows; the
sandbox returns facts and only the worker writes terminal state; Docker socket access is a
privileged boundary held only by the worker.

## Quickstart

Prerequisites: Python 3.12. Local unit/API tests need no database, Redis or Docker.

```powershell
# 1. Local setup + unit/API verification (no services required)
.\task.ps1 setup          # creates .venv and installs the package with dev extras
.\task.ps1 lint           # ruff check src tests scripts
.\task.ps1 test           # 654 non-integration tests (649 passed, 5 skipped on Windows locally)
npm --prefix console ci
npm --prefix console run lint
npm --prefix console run typecheck
npm --prefix console test
npm --prefix console run build
npm --prefix console run e2e   # Playwright Chromium (npx playwright install chromium)

# 2. Full stack (Docker + Compose v2)
docker compose up -d --build
docker compose ps                             # postgres/redis/api/worker/diff-worker/console healthy, migrate exited 0
curl.exe http://localhost:8000/health/ready   # Linux/macOS: curl ...
curl.exe http://localhost:8088/healthz        # console static service
.\task.ps1 smoke          # create -> replay -> real worker -> succeeded + ordered events + console check
docker compose --profile prometheus up -d prometheus   # optional: scrape api:8000/metrics on :9090

# 2b. Kubernetes (kind single node; k3s untested)
kind create cluster --name agent-platform
docker build -t agent-platform:local . && docker build -t agent-platform-console:local console
kind load docker-image agent-platform:local agent-platform-console:local --name agent-platform
.\task.ps1 k8s-apply      # kubectl apply -k deploy\k8s (or: make k8s-apply)
.\task.ps1 k8s-status     # pods Running/Completed, migrate Job 1/1, PVCs Bound
kubectl -n agent-platform port-forward svc/api 18000:8000
kubectl -n agent-platform port-forward svc/console 18088:8080
# API_BASE_URL=http://127.0.0.1:18000 CONSOLE_BASE_URL=http://127.0.0.1:18088 .\task.ps1 smoke

# 3. Integration tests against real PostgreSQL 16 + Redis 7 (CI wires service containers)
#    Point DATABASE_URL / REDIS_URL at local services (the compose file keeps DB/Redis internal).
.\.venv\Scripts\Activate.ps1
alembic upgrade head
pytest -m integration     # PostgreSQL/Redis + Docker sandbox tests
```

Create a run against the running stack (scan `scripts/smoke.py` for the full replay/poll flow):

```bash
curl -s http://localhost:8000/runs \
  -H "content-type: application/json" \
  -H "Idempotency-Key: readme-example-0001" \
  -d '{"agent_name":"echo","agent_version":"0.1.0","input":{"message":"hello"}}'
```

On Linux/macOS use `make setup`, `make lint`, `make test`, `make test-integration`, `make smoke`
(or the equivalent `python -m ...` commands); activate `.venv/bin/activate` before calling
`alembic`, `pytest` or `python scripts/smoke.py` directly. Environment variables are documented in
[`.env.example`](.env.example) (database/Redis URLs, page sizes, timeout/attempt defaults, retry
base/cap, stale threshold, input max bytes, worker id, runner, `STORE_DIR`). Compose publishes only
port 8000; PostgreSQL and Redis are internal to the compose network. Host and container limits:
[`reports/m2-environment.md`](reports/m2-environment.md).

The test sandbox suites need a running Docker daemon and the `python:3.12-slim` image (pulled if
missing). Compatibility: Python 3.12+, Linux/Windows with Docker, PostgreSQL 16, Redis 7.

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
| `POST/GET /mcp/servers`, `POST /mcp/servers/{id}/discover`, `POST /mcp/servers/{id}/health` | M4 MCP server registration, schema-capturing discovery, health ping, `GET /tools?server=&name=` |
| `POST/PATCH /policies` | M4 policy admin: create rules (`scope`, `effect`, `conditions`, `priority`, `enabled`, optional `actor`), versioned edits supersede the old row; identical PATCH is idempotent; 404 `policy_rule_not_found`, 422 validation |
| `GET /approvals?status=`, `POST /approvals/{id}/decide` | M4 approval list with run/tool/arguments summary/reason/expiry and decision API: approve/deny, idempotent repeat, 409 `decision_conflict`/`approval_expired`/`approval_stale`, 404, audit `approval.decide` |
| `GET /runs/{uuid}/budget` | M4 run budget read API: limits/used, remaining clamped at 0, overruns and per-limit exceeded flags; USD values 6dp strings; lazily creates defaults; 404 `run_not_found` |
| `GET /runs/{uuid}/tool-calls` | M4 tool-call history: status, policy rule id/version/effect, latency, args hash/summary and compact result summary (sanitised at read time, no raw output/arguments), audit/approval ids; ordered by step; 404 `run_not_found` |
| `GET /audit?run_id=` | M4 sanitised audit query: actor/run/attempt/action/tool/version/decision/reason_code/approval_id/latency/meta (read-time redaction, no raw bodies); optional run filter; unknown/malformed run 404 `run_not_found`; unpaginated in M4 |
| `POST /tool-calls` | M4 gateway path: resolve tool/version → validate args → ownership/replay → policy (fail-closed `policy_unavailable` on errors) → bounded invoke (default 10 s; `search_policy` 5 s, `query_sql` 3 s) → envelope → persisted `tool_calls`/`audit_events` with `policy_rule_id`/`rule_version`; `require_approval` returns 202 `awaiting_approval` with `approval_id`/`expires_at`, pending approval row, run `blocked` (lease released) and `approval.requested` event, no provider call; `search_policy`/`query_sql` RAG workload tools (SQL guard, allowlist, LIMIT clamp, `mode=ro`, typed `query_rejected`) |
| `GET /health/live`, `GET /health/ready` | Liveness; readiness = database + queue (503 typed) |

Domain errors use `{"error": {"code", "message"}}`; FastAPI request-validation 422s use its
default `{"detail": [...]}`. The inert `EchoRunner` takes `message` (required, ≤ 2000 chars) and
optional `work_seconds` (0–30) / `fail_times` (0–10); sandbox runs take `image` and `command`.
Request/response contracts, failure modes and the Spec vs reality table live in
[`docs/design/001-runtime.md`](docs/design/001-runtime.md) and
[`docs/design/002-sandbox-workspace.md`](docs/design/002-sandbox-workspace.md).

## Verification and evidence

```powershell
.\task.ps1 lint                  # ruff
.\task.ps1 test                  # unit + API (in-memory repository, fake clock/queue)
.\task.ps1 test-integration      # needs DATABASE_URL, REDIS_URL, Docker daemon
.\task.ps1 smoke                 # needs a running compose stack
```

CI (`.github/workflows/ci.yml`) runs three jobs on every push: `lint-test` (ruff + 583
Python non-integration tests + console `npm ci`/ESLint/`tsc --noEmit`/45 Vitest/build/Chromium
+ 22 Playwright e2e against the deterministic harness, including axe and keyboard
accessibility checks),
`integration` (`alembic upgrade head` + 86 tests against PostgreSQL 16 and
Redis 7 service containers, including the Docker sandbox and MCP stdio suites) and
`compose-smoke` (build the stack, wait for readiness, run `scripts/smoke.py`). Reports follow a
fixed structure — Measured / Worse than expected / Decision / Next — and
[`reports/README.md`](reports/README.md) is the index.
Numbers may only appear in the README after they are in a committed report
([`docs/CLAIMS_REGISTER.md`](docs/CLAIMS_REGISTER.md)).

## Design docs and ADRs

This repository is written spec-first; implementation is measured against the spec and the
differences are recorded in each design's **Spec vs reality** section.

- Designs: [001 runtime](docs/design/001-runtime.md) · [002 sandbox + workspace](docs/design/002-sandbox-workspace.md) ·
  [003 triggers/observability/recovery](docs/design/003-scheduler-observability-recovery.md) ·
  [004 MCP gateway/policy](docs/design/004-mcp-gateway-policy.md) ·
  [005 version diff + console](docs/design/005-version-diff-console.md) ·
  [006 delivery](docs/design/006-production-delivery.md).
- ADRs: [001 foundation stack](docs/adr/001-foundation-stack.md),
  [002 content-addressed workspace](docs/adr/002-content-addressed-workspace.md),
  [003 sandbox isolation](docs/adr/003-sandbox-isolation.md),
  [004 trigger identity/schedule](docs/adr/004-trigger-identity-and-schedule.md),
  [005 recovery fencing](docs/adr/005-recovery-fencing.md) and
  [007 observability](docs/adr/007-observability-standard.md) are accepted;
  [006 policy/approval](docs/adr/006-policy-and-approval.md) and 008–010 remain proposed.
- Supporting docs: [architecture](docs/architecture.md) · [design notes (Vietnamese, English technical terms)](docs/design_notes.md) · [case study](docs/case_study.md) ·
  [bug log](docs/bug_log.md) · [project charter](docs/PROJECT_CHARTER.md) ·
  [engineering bar](docs/ENGINEERING_BAR.md) · [review rubric](docs/REVIEW_RUBRIC.md) ·
  [test strategy](docs/TEST_STRATEGY.md) · [threat model](docs/THREAT_MODEL.md) ·
  [security baseline](docs/SECURITY_BASELINE.md) · [runbook](docs/RUNBOOK.md) ·
  [SLO](docs/SLO.md) · [glossary](docs/GLOSSARY.md) · [docs map](docs/README.md).
- Per-milestone work logs: [M1](docs/sessions/M1.md) · [M2](docs/sessions/M2.md) ·
  [M3](docs/sessions/M3.md) · [M4](docs/sessions/M4.md) · [M5](docs/sessions/M5.md) ·
  [M6](docs/sessions/M6.md).

## Repository map

```text
src/agent_platform/
  domain/       state machine, errors, clock, retry math, fingerprint, models
  db/           SQLAlchemy models, PostgreSQL repository, in-memory adapter
  service/      RunService, schedules, queue adapter, retry scheduler, reaper, reconciler
  api/          FastAPI app factory + run/schedule/webhook/event/metrics/MCP-registry/tool-call routers
  worker/       Worker lifecycle, EchoRunner, ToolCallingRunner, SandboxTaskRunner adapter, RQ job entrypoints
  sandbox/      contracts (Limits/SandboxSpec/SandboxResult), Docker runner, bounded output store
  workspace/    manifest v1, content-addressed blob store, snapshot + fail-closed restore
  scheduler/    POSIX cron parser (DST-aware), advisory-lock scheduler loop
  observability/ OTel tracing wrapper, bounded Prometheus metrics, redacted JSON logs
  policy/       M4 policy effects, reason codes, 10-stage order table, approval/budget enums,
                conditions matcher, evaluator, versioned admin/evaluation service, Approval
  model/        M4 run budgets/call accounting, versioned pricing table, BudgetService, model providers + gateway
  mcp/          M4 registry service, schema capture/hash, adapters (ToolAdapter, FakeToolAdapter,
                StdioMcpAdapter, RagToolAdapter + read-only sql_guard), gateway + envelope
                validation/redaction/caps + timeout/rate-limit enforcement, API routers + audit/history views
  versions/     M5 immutable agent version registry, canonical config hash, content-addressed prompt refs
                + M4 tool-definition references; VersionService + API router
  fixtures/     M5 fixture sets: explicit items or RAG golden-set loader (vendored v2 snapshot
                + subsets), canonical content hash, paginated items; FixtureSetService + API router
  diff/         M5 diff jobs: DiffService, dedicated `diffs` worker (controlled base+candidate
                run sets, bounded concurrency/wait, timeouts, failure rules), paired comparison
                rules (outcome classes, latency threshold, flags/explanations, unknown-not-zero),
                detail exclusions/regressions + paginated flagged items; API router
console/        M5 read-only React + TypeScript + Vite console: runtime /config.js API
                base/token, typed API client, layout shell routes /runs, /runs/:id, /diffs,
                /diffs/:id, runs list (filters/pagination/states/badges), run detail
                (summary/timeline/tool calls/partial states), diff create/detail
                (provenance/summary/regressions/exclusions/items/case explanation),
                fixtures, Vitest component tests, Playwright e2e + deterministic mock
                API/static harness
migrations/     Alembic env + 0001_initial .. 0010_m5_registry
tests/          unit/, api/, adversarial/ (matrix rows + PG concurrency + prompt injection), integration/ (real PostgreSQL, Redis/RQ, Docker sandbox, MCP stdio)
scripts/        smoke.py, load_test.py, seed_events.py, seed_fixtures.py, bench_event_query.py,
                chaos_worker.py, chaos_resilience.py, audit_sample.py, model_cost_sample.py,
                workspace benchmark/profile scripts
docs/           designs, ADRs, milestones, working docs, threat model, runbook
reports/        measured reports + evidence index (10/15 gate reports complete; M4 audit sample supporting evidence complete; remaining 5 reports M5/M6)
```

## Limitations and next steps

- **M3 is complete — gate passed 8/8 (M3-T01..T17).** M2 closed with the Docker sandbox, deterministic
  workspace manifest v1, CAS store + fail-closed restore and `RUNNER=sandbox` wiring; the
  benchmark report records tar as the fastest baseline, incremental warm snapshot ~31–35%
  faster than copy but slower than tar, cold CAS/restore + parallel threads slower, and the
  >=40–60% target not met, so **no speedup is claimed** (CAS kept for integrity/dedup/manifest).
  M3-T01 adds the trigger identity migration (`runs.trigger_key` partial unique index,
  `runs.schedule_id`, `schedules` table); M3-T02 adds the PostgreSQL advisory-lock scheduler
  loop that creates exactly one cron run per due slot with a deterministic trigger key and no
  catch-up burst; M3-T03 adds DST-aware slot math (fall-back repeated hour = two runs,
  spring-forward skipped hour = zero runs + warning) and missed-slot warning logs; M3-T04 adds
  the signed webhook trigger (`POST /webhooks/{source}`, HMAC-SHA256 over `timestamp.raw_body`,
  ±300 s skew, constant-time compare, delivery-id/body-hash dedupe, 201/200/401/404/409);
  M3-T05 adds `/schedules` CRUD (cron/timezone/input validation, `next_run_at` recompute,
  enable/disable) and `POST /runs?trigger_type=chat` with an agent-scoped hashed trigger key;
  M3-T06 adds cursor event history (`after_seq`) and SSE replay/poll/heartbeat/close with
  reconnect no-skip/no-duplicate tests; M3-T07 adds lease columns (`attempt_token`, `lease_owner`,
  `lease_expires_at`), token-minting claim, token-guarded heartbeat (5 s) and terminal/retry/
  cancel writes (30 s TTL, stale attempts affect 0 rows); M3-T08 adds the lease-expiry reaper
  (requeue with exponential backoff, fail `lease_expired`, cancel-requested case, guarded so
  racing reapers/completion/late heartbeats cannot double-recover); M3-T09 logs
  `stale_worker_rejected` when a zombie attempt finishes after losing its token, with no
  terminal event (two-worker PG integration test); M3-T10 adds OTel tracing (`run.create` →
  `queue.enqueue` → `worker.claim` → `sandbox.execute` → `worker.complete` span tree, traceparent
  in RQ job metadata, `runs.trace_id`); M3-T11 adds low-cardinality Prometheus metrics with
  `/metrics`, request-latency middleware, runtime gauges from DB and forbidden-label/line-bound
  tests (API process scrape; worker counters wired via injection); M3-T12 adds JSON logs with
  redaction (required fields + secret/PII redaction), structured events and scripted event
  taxonomy checks; `reports/m3-observability.md` is complete; M3-T13 adds `scripts/load_test.py`
  and `reports/load_test.md` (30/50 concurrent: 0 HTTP errors, 30/30 + 50/50 succeeded, GET p95
  13.6-26.2 ms met, POST p95 469/695 ms missed target, single worker queue wait/e2e recorded) plus
  an SSE terminal-drain fix (BUG-017). M3-T14 adds `scripts/seed_events.py` +
  `scripts/bench_event_query.py` and `reports/event_query.md` (100,000 events / 5,000 runs, six
  HTTP scenarios p95 6.9–11.6 ms < 200 ms met, EXPLAIN uses `ix_run_events_run_seq` and
  `ix_runs_status_lease_expires`, no index migration). M3-T15 adds `scripts/chaos_worker.py`
  (compose worker kill + zombie freeze with raw timelines), per-worker `RetryScheduler`
  short-TTL lock failover (BUG-018) and `ceil_schedule_time` delayed-retry scheduling (BUG-019);
  `reports/chaos.md` records worker-kill recovery 40.565 s and zombie recovery 40.350 s (both
  < 60 s target, zombie immunity asserted). M3-T16 adds `service/reconciler.py`
  (queued runs older than 30 s with no queue/scheduled job re-enqueued on a 5 s tick; started jobs
  ignored) and `scripts/chaos_resilience.py` (`redis_restart`, `duplicate_scheduler`, `db_outage`,
  `poison`): Redis crash restart lost 4 queue jobs but all 4 runs succeeded attempt 1 after one
  reconciliation in 26.451 s; two scheduler-enabled workers produced one cron run (+200.7 ms); DB
  outage readiness returned 503 `database=error` while `/health/live` stayed 200 and recovered in
  0.444 s with a new run succeeding; poison `max_attempts=2` failed `lease_expired` on attempt 2
  with no attempt 3. M3-T17 accepts ADR 004/005/007, fills Spec vs reality with the recorded
  honest limitations and passes the M3 gate 8/8; 8/15 reports are complete (`reports/load_test.md`,
  `reports/event_query.md`, `reports/chaos.md` plus earlier milestones). M4 is complete - gate passed 7/7: M4-T01 locks policy order, reason codes, approval states/transitions,
  tool-call statuses and run-budget fields in `policy/enums.py` (6 unit tests). M4-T02 adds
  registry/policy tables (`mcp_servers`, `tool_definitions`, `policy_rules`) with ORM rows and
  2 PostgreSQL migration tests (unique tool version, policy effect check, clean downgrade). M4-T03
  adds `mcp/registry.py` + `mcp/schema.py` + `api/mcp.py`: `POST/GET /mcp/servers`,
  `POST /mcp/servers/{id}/discover`, `POST /mcp/servers/{id}/health`, `GET /tools?server=&name=`
  with captured input/output schemas, canonical schema hash, idempotent repeat discovery,
  409 conflict, 422 malformed schema and 502 unavailable-server health updates (10 new tests).
  M4-T04 adds `mcp/adapters/` (`ToolAdapter`, deterministic `FakeToolAdapter`, real
  `StdioMcpAdapter` using pinned `mcp==2.4.0`), default app wiring and a real MCP SDK stdio
  fixture integration test (ping, discovery schemas, `search_policy`/`query_sql` calls). M4-T05
  adds `mcp/gateway.py` + `api/tool_calls.py` + migration `0006_m4_tool_calls`:
  `POST /tool-calls` resolves registered tools/versions, validates arguments (schema + 16 KiB cap),
  enforces running-run/attempt-token ownership and step replay uniqueness, evaluates policy
  (priority, deny beats allow, default deny), invokes through the adapter, returns a basic
  envelope and persists sanitized `tool_calls`/`audit_events` rows; every failure path has a
  reason code and test (3 arg + 3 policy + 8 API + 2 PG tests).
- **`EchoRunner` is inert** — it echoes input and simulates work/failures; real workloads run in
  the Docker sandbox runner.
- **Chaos is measured on the compose stack (M3-T15+T16).** Worker kill, zombie freeze, Redis
  crash restart reconciliation, duplicate scheduler, DB outage readiness and poison attempt limit
  are documented in `reports/chaos.md`. Reconciliation runs on a 5 s tick with a 30 s queued-age
  threshold; readiness can take ~4 s to report a failed dependency because the check waits on its
  connection attempt. Chaos harnesses are separate from CI correctness tests.
- **M4 is complete - gate passed 7/7 (M4-T01..T17).** The policy enums/order table, registry/policy migration
  `0005_m4_registry`, registry API, adapters (`ToolAdapter`, `FakeToolAdapter`, `StdioMcpAdapter`
  on `mcp==2.4.0`), gateway call path (`POST /tool-calls` + migration `0006_m4_tool_calls`),
  result envelope hardening (redaction, 256 KiB raw / 32 KiB model caps, `truncated=true` preview,
  compact summary with no raw payload), deterministic policy rules (priority ordering,
  deny > require_approval > allow ties, validated conditions, versioned `POST/PATCH /policies`
  supersede semantics, `policy_unavailable` fail-closed on lookup/evaluation errors), approval
  creation/suspension (migration `0007_m4_approvals`, pending approval + `awaiting_approval` tool
  call, run `blocked` with lease released and `attempt_token` kept, `approval.requested` event,
  202 response, guarded-suspend race fails closed stale), the approval decide API
  (`GET /approvals`, `POST /approvals/{id}/decide`, idempotent repeat,
  conflict/expired/stale 409s, decision audit, atomic one-time `used_at` consume guard), the
  resume job path (migration `0008_m4_resume` with `runs.state` step cursor, approve-enqueued
  resume job, `blocked -> running` on the same attempt token with `run.resumed`, tool-script
  re-entry at the saved step and once-only approved execution), run budgets/model call
  accounting (migration `0009_m4_budgets`, versioned pricing config, pre-check tokens/cost,
  exact post-accounting, overrun increments, `tokens_unknown` never zero) and the model gateway
  wrapper (fake default or OpenAI-compatible HTTP provider via `MODEL_PROVIDER_URL`; pre/post
  `budget_exceeded`, unknown usage, safe provider errors; `GET /runs/{id}/budget`) are in
  place, along with RAG workload tools `search_policy`/`query_sql` via `RagToolAdapter`
  (schema limits, deterministic citations, SQL guard adapted from `mcp-sql-agent` with
  allowlist, 200-row clamp, `mode=ro` + authorizer, 3 s statement deadline) and gateway
  per-tool timeouts (default 10 s; 5 s/3 s), plus read-only tool-call history
  (`GET /runs/{id}/tool-calls`, no raw output/arguments), sanitised audit query
  (`GET /audit?run_id=`, read-time redaction with actor/run/attempt/tool/version/decision/
  reason) and the supporting `reports/m4-audit_sample.md`; the full 18-row adversarial matrix
  is implemented as named tests (`tests/adversarial/`, 18/18 expected vs actual in
  `reports/policy_adversarial.md`), with policy decision latency p50 0.0162 ms / p95
  0.0200 ms (<10 ms budget), fail-closed proof and a per-`(run, tool)` rate limit
  (`TOOL_MAX_CALLS_PER_RUN=20`; rate-limited calls denied before invoke, no queue storm;
  best-effort per-process count recorded as limitation); the real `search_policy`
  prompt-injection scenario (`tests/adversarial/test_prompt_injection_workload.py`) confirms
  injected output stays untrusted data, policy/rules do not change, follow-on `query_sql` is
  denied before invocation and the SQLite DB is untouched; `reports/model_cost.md` (M4-T17)
  records 8 deterministic fake scenarios (pre-check refusals, post overrun `overruns=1`,
  `tokens_unknown` cost NULL; no paid API call), ADR 006 is accepted, design 004 Spec vs
  reality is filled and M4 closes with gate 7/7 (reports 10/15). Version diff and console
  (M5) are in progress: M5-T01 adds migration `0010_m5_registry` (agents, immutable
  `agent_versions` via PG trigger, fixture_sets, fixtures, diff_jobs, diff_items, nullable
  runs.agent_version_id FK), M5-T02 adds the version registry API (`POST/GET
  /agents/{name}/versions`, `GET /agent-versions/{id}`, canonical `config_hash`,
  content-addressed `prompt_ref` over UTF-8 prompt text which is not stored, M4
  tool-definition references, 409 `version_exists`, 404 unknown) and M5-T03 adds fixture
  sets from the RAG golden v2 snapshot (`projects/02-rag-agent/eval/golden.jsonl`, 150
  questions, vendored at `src/agent_platform/fixtures/data/rag_banking_golden_v2.jsonl`,
  canonical hash over sorted `{name,payload}` items, deterministic `smoke` 5-row subset,
  paginated items, `scripts/seed_fixtures.py` idempotent by hash) and M5-T04 adds the async
  diff job API (`POST /diffs` -> 202) with a dedicated `diff-worker` on RQ queue `diffs`
  (controlled base/candidate run sets, `trigger_type=diff`, `runs.agent_version_id` links,
  bounded concurrency/wait, explicit timeout exclusions, `base_run_failures`/
  `candidate_run_failures`/partial failure handling; `DIFF_WORKER_ENABLED`); M5-T05 adds
  paired comparison (`diff/compare.py`, wired before `diff_items` persistence): normalized
  outcomes `answered`/`refused`/`failed`/`timed_out`/`cancelled`/`unknown`, nullable
  latency/cost/tokens from runs/model calls, flags `outcome_changed`/`new_failure`/
  `fixed_failure`/`latency_regression`/`cost_delta` plus explanation codes, inclusive latency
  threshold max(50 ms, 20% of base) on completed pairs, uncontrolled concurrency suppression,
  `invalid_outcome` exclusions, unknown cost/tokens never zero (affected summary sums null),
  and summary keys `compared`/`excluded`/`cost_delta_sum`/`tokens_in_sum`/`tokens_out_sum`/
  `unknown_cost_n`/answered counts; provenance records concurrency sides, `uncontrolled` and
  the threshold; M5-T06 fills the read API (`GET /diffs/{id}` with persisted exclusions
  `{fixture_id, side, reason}`, regressions and separate fixed failures; `GET
  /diffs/{id}/items?limit=&offset=&flag=` paginated/filterable with validated known flags
  and filtered count; `GET /diffs/{id}/items/{fixture}` by fixture id or name with nullable
  cost 6dp strings, run links, outcomes, metrics, flags/codes/exclusions and state-specific
  empty sections for queued/failed diffs; unknown item 404 `diff_item_not_found`); M5-T07
  scaffolds `console/` (Vite 7 + React 19 + TypeScript 5.9, ESLint 9, Vitest 5; runtime
  `/config.js` reads `window.__CONSOLE_CONFIG__` with API base/token and a config-error
  screen, no token baked; typed `ApiClient`/`ApiError` covering runs/events/tool-calls/
  versions/fixtures/diffs/items/createDiff; layout shell routes `/runs`, `/runs/:runId`,
  `/diffs`, `/diffs/:diffId` with accessible skip/nav/main/footer and placeholder pages;
  CI runs console lint, `tsc --noEmit`, 9 Vitest tests and build); M5-T08 adds the `/runs`
  list view (`GET /runs` validated `trigger_type` filter in SQL/memory/service/API; URL
  filters `status`/`agent`/`trigger`/`offset`, limit 20, Previous/Next pagination with
  `Showing X–Y of Z runs`/`Page N of M`, Apply resets offset and Reset clears filters,
  text+glyph+tone `StatusBadge` for all seven statuses, distinct loading/empty/error
  states with API code/message and Retry, aborted stale requests never shown as current,
  hostile names rendered as text, story-like fixtures in `src/fixtures/runs.ts`; 16 new
  Vitest tests = 25 total; Playwright 1.66 Chromium e2e list with deterministic
  `e2e/server.mjs` mock API/static harness covering list/pagination, filters/reset,
  empty, error+retry and XSS text = 5 tests; CI installs Chromium and runs `npm run e2e`);
  M5-T09 adds `/runs/:runId` detail (`RunDetailPage.tsx`: independent fetches for run,
  cursor-paginated events and sanitised tool calls; summary/failure class/trace/timestamps;
  `sortEventsBySeq` dedupe+ascending order; ordered timeline with transitions/attempt/
  code/message; compact tool-call table step/tool/status/policy/latency/output bytes/error
  with raw `result_summary`/`args_summary`/run `output` never rendered; partial failure
  keeps summary+tool calls; loading/empty/error+Retry per section; `Back to runs` and
  keyboard Tab focus; 2 events helper + 6 RunDetailPage Vitest = 33 total; 4 Playwright
  run-detail tests covering shuffled timeline order, partial retry, unknown-run error,
  keyboard navigation = 9 total; build JS 285.45 kB / 89.30 kB gzip); M5-T10 adds the diff
  views (`DiffsPage.tsx`: agent versions/fixture sets/recent diffs with independent
  loading/empty/error+Retry, create form base/candidate/fixture/concurrency 1..32 with
  client validation and API error alert, POST `/diffs` then navigate; `DiffDetailPage.tsx`:
  queued/running 1 s auto-poll + `Refresh status`, failed alert with `error_code`, load
  Retry, provenance hashes/concurrency sides/uncontrolled/latency threshold/environment/
  timestamps, summary null as `—` never zero, regressions/fixed failures/exclusions,
  paginated flagged items with independent error+Retry, per-case explanation via
  single-item API with run links/tokens/flags/codes and Close; fixtures in
  `src/fixtures/diffs.ts`; 5 DiffsPage + 7 DiffDetailPage Vitest = 45 total; Playwright
  `e2e/diff-flow.spec.ts` 3 tests = 12 total covering create→pending→auto-poll→case
  explanation, failed diff, flag filter; build JS 309.53 kB / 93.67 kB gzip); M5-T11
  adds the accessibility pass (`e2e/accessibility.spec.ts`: 10 more Playwright = 22 total;
  axe WCAG 2 A/AA + 2.1 A/AA 0 violations across all routes, error/partial/failed states
  and dark scheme; status badges label+glyph; keyboard filters/reset/pagination, diffs
  focus order, case explanation open/close and timeline retry; manual checklist
  `console/A11Y_CHECKLIST.md` records limitations); M5-T12 adds the real two-version RAG
  compare: thin `workloads/rag.py` `RagWorkloadRunner` (`RUNNER=rag`, strict version
  settings, real sibling `ExtractiveAnswerer`, bounded `answered`/`refused` output, cached
  index/evaluator, `rag_*` error codes, optional `rag` extra) + `rq_worker_class`
  SimpleWorker on Windows/`RQ_SIMPLE_WORKER` + diff job RQ timeout 7300 s +
  preregistered `scripts/run_real_version_diff.py`; diff
  `3628da47-d6bb-4ca6-92b9-d94a505e2916` on full 150-question golden set (baseline
  `min_overlap=0.3` vs candidate `0.95`): 150/150 compared, 0 excluded, 44
  `outcome_changed` (answered 120 -> 76), 30 unanswerable refused both sides, 0 new/fixed
  failures, 1 `latency_regression` (q-057 31 -> 97 ms; single sample), 45 regressions,
  cost/token sums null with 150 unknown, ~48.6 s; raw
  `reports/local/version_diff.json`; 33 new Python tests = 616 non-integration (611
  passed, 5 Windows skips) + 86 integration; M5-T13 adds the static console compose
  service (`console/Dockerfile` Node 22 build -> unprivileged nginx 101 :8080, runtime
  config script, same-origin `/api/` proxy, `check-bundle.mjs` scan 0 findings), console
  smoke checks in `scripts/smoke.py` and CI `compose-smoke`, complete reports
  `version_diff.md`/`console_e2e.md`, accepted ADR 008/009 and design 005 Spec vs reality;
  3 new smoke tests = 619 non-integration (614 passed, 5 Windows skips) + 86 integration,
  M5 gate 8/8. M6-T01 adds final compose healthchecks (api `/health/ready`, console
  `127.0.0.1:8080/healthz`, worker/diff-worker RQ queue registration via
  `worker/healthcheck.py`), Redis AOF + `redisdata`, workspace volume (`STORE_DIR=/data/workspace`),
  opt-in `prometheus` profile scraping `api:8000/metrics`, restart policies and 6 unit tests
  = 625 non-integration (620 passed, 5 Windows skips); clean start 45.3 s no-cache with base
  images warm (`reports/clean_start.md`). M6-T02 makes `Dockerfile` two-stage (`builder`
  virtualenv -> `runtime`, `USER 10001:10001`), pins Dockerfile and compose base digests
  (`@sha256:`), excludes `.env`/console/deploy/node_modules from build context, and records
  supporting `reports/image_audit.md` (app 11 layers/~353 MB, console 13 layers/~74.6 MB,
  `docker history` 0 secret hits; 4 new tests = 629 non-integration, 624 passed, 5 Windows
  skips). M6-T03/T04 add `deploy/k8s/` Kustomize manifests (migration Job, probes, resources,
  non-root/read-only app pods, StatefulSets with PVCs, example Secret) verified on kind v0.31.0
  single-node K8s v1.35.0 (steady state 30.6 s, 0 restarts, migrate 1/1, smoke exit 0; k3s
  untested; 5 new tests = 634 non-integration, 629 passed, 5 Windows skips). M6-T05 finalizes
  G1-G5 PR gates (read-only permissions, concurrency cancel-in-progress, job timeouts,
  JUnit skip guard, explicit G5 fast-regression job; 5 new tests = 639 non-integration, 634
  passed, 5 Windows skips; `reports/ci_gates.md`). M6-T06 adds `.github/workflows/nightly.yml`
  (cron + dispatch heavy jobs: full 20k/50k workspace benchmark, load 30/50, chaos with
  worker scale 2, Playwright e2e, summary job; dispatch run `51566753118` all green, 9
  artifact files + markdown summary, ~25.5 min) and `release.yml` (tag `v*` + dispatch:
  tagged app/console image tarballs, `SHA256SUMS`, notes from verification matrix, GitHub
  release on tag push; dispatch dry-run `51563984567` green, no release created; 7 new tests
  = 646 non-integration, 641 passed, 5 Windows skips; `reports/heavy_ci.md`). M6-T07 fills
  `docs/SLO.md` from measured reports with explicit `unmeasured` gaps and keeps the missed
  POST `/runs` p95 visible (2 new tests = 648 non-integration, 643 passed, 5 Windows skips).
  M6-T08 exercises the runbook (sections 1-8/11-14 verified; DB/Redis outages, backlog,
  pg_dump/workspace restore, kind re-apply), adds `agent_platform.workspace.verify` CLI,
  compose `workspace-init` + K8s `fsGroup` fixes for workspace volume ownership, corrects
  broken runbook commands/API-token claim (2 new tests = 650 non-integration, 645 passed, 5
  Windows skips; `reports/runbook_exercise.md`). M6-T09 drills rollback (rc.2→rc.1 ready
  7.91 s, history unchanged, rc.1 smoke ok, rc.2 redeploy 15.27 s), adds `APP_TAG` compose
  tags + rollback task/Makefile target, and `.gitattributes` LF pin for `*.sh` after a Windows
  CRLF checkout broke the console image (BUG-025; 2 new tests = 652 non-integration, 647
  passed, 5 Windows skips; `reports/release_review.md` §1). M6-T10 reviews the threat model
  (28/28 rows final: 24 mitigated, 4 accepted with reasons), accepts ADRs 001-010/designs
  001-006 and fills design 006 Spec vs reality, lists accepted risks in README limitations
  (2 doc tests = 654 non-integration, 649 passed, 5 Windows skips; `reports/release_review.md`
  §2-3). Compose smoke
  still uses `EchoRunner` and API authentication is not built yet -
  the control plane assumes a single trusted caller.
- **Queue failure after commit** returns 503 `queue_unavailable` and leaves a durable `queued`
  run. Redis restart reconciliation re-enqueues queued runs with no queue/scheduled job after
  `RECONCILE_AGE_SECONDS` (30 s default); before that threshold a lost job stays queued.
- Explicitly **not** claimed: production readiness, high availability, exactly-once execution, or
  performance beyond what a committed report measured.
- **Security and deployment accepted risks (M6-T10 review):** single-host compose has no HA;
  kind PostgreSQL/Redis are dev-grade with an example Secret; API token authentication is not
  built (the static console token is forwarded, not enforced; single tenant, single trusted
  caller); the workspace store is passive with no per-run authorization; side effects are
  at-least-once; base images are digest-pinned and npm is lock-filed, but Python dependencies
  use bounded ranges with no hash lock, CVE scan or SBOM; there was no penetration test or
  certification (threat review + adversarial tests only). Details:
  [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md), [`reports/release_review.md`](reports/release_review.md)
  §2-3.

## Contributing

Local setup, test layers, commit style and review expectations are in
[`CONTRIBUTING.md`](CONTRIBUTING.md). Security reports and the current trust model are in
[`SECURITY.md`](SECURITY.md).

## License

MIT — see [LICENSE](LICENSE).
