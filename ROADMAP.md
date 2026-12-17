# Roadmap — NVIDIA AI Agent Platform Intern (Summer 2027) & Portfolio Projects

## 1. Bối cảnh & đánh giá CV hiện tại

**Hồ sơ:** Nguyen Hong Nhat Long — Information Systems (UIT, VNU HCM), Sep 2022 – Nov 2026 (GPA 3.0/4.0). Kinh nghiệm HQSoft SWE Intern (T-SQL → PL/pgSQL migration 10M+ rows, verification framework, report turnaround -65%). Projects: `mcp-sql-agent` (MCP server 5 tools, RAG, MRR 0.91), Azure Databricks telemetry pipeline, `rag-banking-assistant` (hybrid BM25 + fastembed + FastAPI, 130 câu eval). TOEIC L&R 595 · S&W 280/400.

**Điểm mạnh bán được:** Python, SQL/PostgreSQL/SQL Server, backend/REST/FastAPI, MCP + tool calling, RAG + evaluation, data pipeline, verification/testing mindset, viết design doc/spec.
**Gap lớn:** không có PyTorch/C++/CUDA; GPU/inference optimization chưa có; Linux mới ở mức "basics"; concurrency chưa thể hiện; unit/integration test chưa được nhấn; không có React/TypeScript; tiếng Anh còn yếu cho phỏng vấn NVIDIA.

### Đánh giá 2 JD NVIDIA đã đọc

| JD | Vị trí | Độ phù hợp CV | Gap chính |
|---|---|---|---|
| JR2031426 | AI Acceleration and Optimization Intern – 2027 (BioNeMo, Hanoi/HCM) | **Thấp ~25–35%** | PyTorch hands-on, C++, CUDA/Triton, GPU architecture/profiling, quantization/serving, protein models; eligibility "currently pursuing" |
| JR2031453 | Software Engineer Intern, AI Agent Platform – Summer 2027 (HCM/Hanoi) | **Cao ~70–80% kỹ thuật** | eligibility "enrolled for duration", Linux CLI, concurrency, automated tests, React/TS (điểm cộng), tiếng Anh |

**Kết luận:** tập trung vào **JR2031453 (AI Agent Platform)** làm mục tiêu chính. JD BioNeMo chỉ nên coi là nhánh học thêm sau (PyTorch/Triton/serving) nếu muốn mở rộng, không phải đặt cược chính.

### Xu hướng 2027–2028 (tóm tắt)

- Xu hướng lớn: chuyển từ train sang **inference/cost optimization**, GPU khan hiếm → kỹ sư giúp chạy nhiều hơn trên mỗi GPU được săn đón.
- JD BioNeMo là **ngách hẹp** trong xu hướng đó (bio + CUDA/Triton + TensorRT-LLM); số vị trí ít.
- Thị trường VN 2027–2028 tuyển nhiều nhất vẫn là **LLM application (RAG/agents), AI integration, data engineering, backend**.
- Với CV hiện tại, các mảng tuyển được ngay: AI/LLM Application Engineer (mạnh nhất), Data Engineer/Analytics Engineer (rất mạnh), Junior Backend/Integration Engineer, MLOps junior (trung bình).
- Vì tốt nghiệp Nov 2026, từ 2027 nên nhắm **junior/full-time**; với intern Summer 2027 phải kiểm tra điều kiện **còn enrolled** (nếu không đủ thì chuyển sang graduate/junior roles).

---

## 2. Mục tiêu chiến lược

1. Tạo bằng chứng "junior thật" (tự chia việc, tự test, tự đo, tự vận hành, bàn giao được) — theo chuẩn `JD_CALIBRATION.md`.
2. Xây **1 repo flagship** mô phỏng đúng AI Agent Platform của NVIDIA ở mức production, vượt JD một bậc.
3. Dùng `02-rag-agent` hiện có làm workload thật chạy trên platform → câu chuyện end-to-end.
4. Trình bày trên CV/GitHub/LinkedIn bằng số đo có file report, không bịa metric.
5. Xử lý song song 2 rào cản: **student eligibility** và **tiếng Anh kỹ thuật**.

---

## 3. Project roadmap

### 3.1 Flagship: `04-agent-platform` — Agent Runtime Platform

**Repo đề xuất:** `agent-runtime-platform`
**Một câu:** Platform đóng gói agent một lần, chạy theo cron/API/webhook/chat trong môi trường cô lập, có workspace snapshot/restore, MCP tool gateway, policy an toàn, observability và so sánh version — kèm benchmark, load/chaos test, K8s và docs.

**Non-goals:** không xây thêm chatbot/RAG mới; không fine-tune model; không làm multi-tenant billing phức tạp; không tự viết orchestrator thay Kubernetes; không tuyên bố "production-ready" khi chưa có load/chaos/deploy thật.

#### Kiến trúc

```
Client/API/Webhook/Cron/Chat
            │
      Control Plane
  FastAPI + PostgreSQL + Redis queue
  (runs, events, agent_versions, tools, artifacts, approvals)
            │
      Worker + Scheduler
  queued → running → blocked → failed/succeeded/cancelled
  retry/backoff · idempotency · cancel · timeout · crash recovery
            │
      Sandbox Runner (Docker per-run)
  non-root · resource limits · read-only rootfs
  temp workspace · secrets injection · egress allowlist
            │
   Workspace Store (content-addressed)
   snapshot/restore: manifest + dedup + parallel streaming + packing
            │
   Agent + MCP Tool Gateway + Model Gateway
   tool schema validation · allowlist · approval gate
   timeout · token/cost budget · audit log
            │
   Observability
   OpenTelemetry trace per run · Prometheus metrics
   structured JSON logs · SSE live status · event timeline
            │
   React/TypeScript Console
   run status · activity log · version diff · regressions
```

#### Data model tối thiểu (PostgreSQL)

- `agent_versions`: id, name, config (model, prompt, tool list), created_at, hash.
- `runs`: id, agent_version_id, trigger_type (cron/api/webhook/chat), status, started_at, finished_at, duration_ms, token_in/out, cost, error_class, parent_run_id.
- `run_events`: id, run_id, seq, type, payload JSONB, ts; index `(run_id, seq)`.
- `tools` / `tool_calls`: tool name, schema, policy, args/result summary, status, latency.
- `artifacts`: run_id, path, content_hash, size; snapshot manifest.
- `approvals`: run_id, tool_call_id, reason, decision, decided_at.
- `api_keys` / `secrets` metadata (không commit secret thật).

#### API tối thiểu

- `POST /runs` (start on demand), `GET /runs` (filter status/agent/date, paginate), `GET /runs/{id}`, `POST /runs/{id}/cancel`, `GET /runs/{id}/events` (SSE + pagination), `GET /runs/{id}/logs`.
- `GET /agents`, `GET /agents/{name}/versions`, `POST /agents/{name}/versions`.
- `POST /diff` (compare 2 versions/runs): outcome, duration, token/cost, error taxonomy, artifact hash, regressions.
- `POST /tools/register`, `GET /tools`, policy CRUD; `POST /approvals/{id}/decide`.
- `GET /health`, `GET /metrics`.

#### Map JD → deliverable (vượt JD một bậc)

| JD yêu cầu | Deliverable phải có |
|---|---|
| Chạy agent theo schedule/on-demand/chat | Scheduler cron + API + webhook; queue Redis + worker; idempotency, retry/backoff, cancel, timeout, crash recovery |
| Mỗi run cô lập | Docker runner per-run: non-root, resource limit, read-only rootfs, workspace tạm, secrets injection, egress allowlist |
| Speed up save/restore working files + benchmark | Content-addressed snapshot: manifest + dedup + parallel streaming + packing; benchmark **20k–50k files** vs naive copy/tar; profile cProfile/py-spy; báo cáo p50/p95/throughput |
| Safety rules / model access / file storage / monitoring | Policy engine allow/deny/approval; tool allowlist; token/cost budget; model gateway quota; audit log; OTel + Prometheus + JSON logs |
| Tool calling / MCP | MCP tool gateway: đăng ký server, validate schema, timeout, permission, log từng tool call |
| So sánh 2 version agent | Diff API + React/TS console: outcome, duration, token/cost, error taxonomy, artifact hash, regression highlight |
| Run status + activity log | State machine rõ ràng; event log index; API filter/paginate; SSE live status; link tới log chi tiết |
| Backend fundamentals | FastAPI + PostgreSQL (migration, index, transaction), concurrency, REST contract, ≥80 test |
| Docker/K8s/Linux/Git | Compose + K8s manifests (kind/k3s), GitHub Actions CI, load test k6/Locust, chaos test kill worker giữa run |
| React + TypeScript | Web console tối giản nhưng thật: run status, activity log, version diff; Playwright e2e |
| Metrics/tracing/logging | OTel span theo run, Prometheus metrics, structured log, SSE event stream |

#### Milestones

**M1 — Foundation**
- FastAPI skeleton + PostgreSQL migrations + Redis queue + worker.
- Run state machine + retries/timeouts/idempotency keys.
- REST contract + ≥20 unit/integration tests; ruff + pytest; GitHub Actions CI xanh.
- Design doc `docs/design/001-runtime.md` (interface, state machine, failure modes, non-goals) viết trước code.
- Acceptance: `docker compose up` chạy API + worker; tạo run qua API và thấy trạng thái chuyển trạng thái; CI xanh.

**M2 — Sandbox & workspace benchmark**
- Docker runner per-run với isolation controls; secrets injection; resource limit.
- Workspace store content-addressed; snapshot/restore với dedup, parallel streaming, packing.
- Benchmark harness: 20k–50k files; so sánh naive copy vs tar vs content-addressed + parallel; đo wall time, p50/p95, CPU/IO; profile bằng cProfile/py-spy.
- Artifacts: `reports/snapshot_benchmark.md`, `docs/adr/001-snapshot-algorithm.md`, `docs/adr/002-isolation.md`.
- Acceptance: restore/save chạy đúng; benchmark có bảng số; speedup mục tiêu ≥40–60% so với naive; report có profiling evidence.

**M3 — Scheduler, status, observability**
- Cron + API + webhook triggers; cancel/timeout; retry/backoff; crash recovery (kill worker giữa run).
- Run events + SSE + paginated API; status derive (blocked/failed/healthy); activity log link.
- Structured logs + OpenTelemetry trace theo run; Prometheus metrics.
- Load test 30–50 concurrent runs; chaos test kill worker/Redis hiccup.
- Acceptance: p95 API ≤ 150–200ms; kill worker không mất run, recovery <60s; event query 100k bản ghi <200ms nhờ index/pagination; report `reports/load_test.md`, `reports/chaos.md`.

**M4 — MCP tool gateway & policy**
- Đăng ký MCP server/tool schema; allowlist, approval gate, timeout, rate limit, audit log.
- Model gateway: quota, token/cost budget, cost tracking theo run.
- Adversarial tests: unsafe tool, prompt injection, budget exceed, unauthorized tool.
- Acceptance: policy engine test matrix; audit trail đầy đủ; adversarial tests có pass/fail rõ ràng; ADR `docs/adr/003-policy-engine.md`.

**M5 — Version diff + console**
- Diff API: outcome, duration, token/cost, error taxonomy, artifact hash, regression highlight.
- React/TS console: run list/status, activity log, diff view; Playwright e2e.
- Acceptance: so sánh 2 version agent thật trên golden set; console chạy trong compose; e2e xanh; report `reports/version_diff.md`.

**M6 — Production delivery**
- Docker Compose + K8s manifests (kind/k3s) chạy được.
- OTel/Prometheus dashboards (tối giản), SLO doc, runbook rollback/alert.
- Chaos + security checklist; demo GIF/video 60–90s; README hoàn chỉnh; tag `v0.1.0`.
- Acceptance: người khác chạy được theo README trong ≤10 phút; design doc có mục "Spec vs reality"; 4 ADR accepted; CI gates (test, lint, e2e, benchmark regression) hoạt động.

#### Ngưỡng "vượt JD" nên nhắm

- 30–50 concurrent runs; p95 API ≤ 150–200ms.
- Kill worker giữa run: không mất run, recovery <60s.
- Snapshot 20k file nhanh hơn naive ≥40–60%, có profile đi kèm.
- Event query 100k bản ghi <200ms.
- ≥80 test; e2e Playwright; CI xanh; benchmark regression gate.

#### Definition of Done

- [ ] `docker compose up` hoặc K8s chạy được từ repo sạch.
- [ ] Demo chạy agent thật (từ `02-rag-agent`) qua platform.
- [ ] Benchmark snapshot/restore + profile report có số.
- [ ] Load + chaos report có số p95/recovery.
- [ ] MCP gateway + policy + audit + adversarial tests.
- [ ] Diff API + React/TS console + e2e.
- [ ] Design doc + ADRs + runbook + SLO + "Spec vs reality".
- [ ] CI gates xanh, tag `v0.1.0`, demo video, README 30 giây hiểu.

---

### 3.2 Supporting: nâng `02-rag-agent` thành agent chạy trên platform

Không tạo repo mới — dùng `rag-banking-assistant` làm workload thật.

- Bọc MCP tools `search_policy`, `query_sql` vào tool gateway; thêm tool schema + permission.
- Chạy cùng golden set qua 2 version agent để sinh dữ liệu cho màn diff.
- Thêm unit/integration tests cho tool schema, concurrency, timeout, budget.
- Acceptance: platform chạy được agent này end-to-end; diff report có ít nhất 2 version; tests tăng thêm và CI xanh.

---

### 3.3 Optional — chỉ làm sau khi flagship xong

`agent-eval-harness` (tách repo hoặc gộp vào M5): versioned config (prompt/model/tools), chạy golden set, so sánh outcome/latency/cost, regression gate CI. **Không làm nếu flagship chưa xong** — tránh dàn trải; 1 repo sâu hơn 3 repo nông.

---

## 4. CV / GitHub / LinkedIn

### CV
- Thêm project flagship lên đầu; mọi bullet phải có số thật từ `reports/`:
  - Built agent runtime platform (Python/FastAPI, PostgreSQL, Redis, Docker) running isolated agent sessions from cron/API/chat; 50 concurrent runs, p95 API ___ms, crash recovery <___s after worker kill.
  - Reduced workspace snapshot/restore p95 by ___% on ___ files via content-addressed dedupe, parallel streaming and batching; benchmark + profiling reports included.
  - Implemented MCP tool gateway + policy engine (allowlist, approval gate, timeouts, token/cost budget, audit log); validated unsafe-tool and prompt-injection scenarios.
  - Built version-diff API and React/TypeScript console comparing outcome, latency, cost and regressions across agent versions; Playwright e2e in CI.
  - Deployed with Docker Compose/Kubernetes (kind), OpenTelemetry + Prometheus, load/chaos tests and CI gates; design doc + ADRs + runbook.
- Cập nhật Summary theo hướng Backend + AI Agent Platform Engineer.
- Skills bổ sung: PostgreSQL, Redis, concurrency, MCP, OpenTelemetry, Prometheus, Kubernetes, React/TypeScript, performance profiling, Linux CLI.
- Đưa `mcp-sql-agent` (5 MCP tools, read-only guards) lên nổi bật; bổ sung dòng automated tests nếu có.
- Ghi rõ thời gian enrollment hiện tại nếu vẫn còn student.

### GitHub
- Pin repo; README 30 giây hiểu: Problem → Architecture diagram → Benchmark table → Demo GIF → links `Design / ADRs / Results / Limitations`.
- Mỗi số trong README trỏ tới file trong `reports/`.
- Commit theo mốc, push từng phiên theo `EXECUTION_PLAYBOOK.md`; không dồn cục cuối.
- Docs/README tiếng Anh.

### LinkedIn
- Headline: `Backend + AI Agent Platform Engineer | Python · MCP · Sandboxed Runtimes · PostgreSQL`.
- Featured post: architecture diagram + 3 số đo được + 2 quyết định kỹ thuật/limitation (ví dụ: "Why content-addressed snapshots over tar-copy — 30k files benchmark").
- Pin repo, link demo video 60–90s.
- Có thể viết 1 bài ngắn về snapshot benchmark, crash recovery, MCP safety.

---

## 5. Risks & gates

- **Eligibility:** JD yêu cầu enrolled trong suốt internship. CV ghi Sep 2022 – Nov 2026 → nếu đã tốt nghiệp, khả năng không đủ điều kiện Summer 2027. Xác nhận trước; nếu không đủ, chuyển sang junior/full-time AI Agent Platform/Backend roles.
- **English:** TOEIC 595/280 → cần luyện phỏng vấn kỹ thuật tiếng Anh; README/design doc tiếng Anh là bằng chứng.
- **Linux:** nâng từ "basics" lên dùng thực tế CLI (shell, process, permission, pipe) và thể hiện trong project.
- **Chống over-engineering:** mỗi tính năng phải trả lời "metric nào chứng minh có ích?"; không thêm công nghệ ngoài plan; trễ thì cắt optional trước, không cắt test/docs.
- **Chống fake:** không ghi production-ready khi chưa load/chaos/deploy; không bịa scale/metric.

---

## 6. Thứ tự thực hiện sau khi file roadmap được lưu

1. Xác nhận eligibility + cập nhật CV summary/skills.
2. `04-agent-platform`: M1 (design doc + skeleton + tests + CI).
3. M2 benchmark snapshot/restore → M3 scheduler/status/obs → M4 MCP/policy → M5 diff/console → M6 delivery.
4. Nâng `02-rag-agent` làm workload (song song sau M3/M4).
5. Cập nhật CV/GitHub/LinkedIn bằng số đo thật.
6. Nếu còn thời gian: optional `agent-eval-harness` hoặc học nhánh PyTorch/Triton/serving cho JD BioNeMo.
