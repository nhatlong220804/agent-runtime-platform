# Ghi chú thiết kế — Architectural Patterns và Production Considerations

| Field | Giá trị |
|---|---|
| Trạng thái | living document — cập nhật liên tục khi có số đo, bài học hoặc thay đổi quyết định |
| Cập nhật lần cuối | 2026-12-20 |
| Phạm vi | Vì sao hệ thống được tổ chức như hiện tại, điểm nào chịu được áp lực production, phần nào còn planned, phần nào chưa được verified |
| Liên quan | [architecture.md](architecture.md) · [design/001](design/001-runtime.md) · [design/002](design/002-sandbox-workspace.md) · [design/003](design/003-scheduler-observability-recovery.md) · [ADRs](adr/) · [bug_log.md](bug_log.md) |

Tài liệu này là **living document** (tài liệu sống): khi một benchmark thay thế estimate, một
milestone thay đổi boundary, phát hiện failure thật, hoặc adopt/reject một design pattern, hãy
thêm một dòng vào [Update log](#update-log) và sửa section liên quan. Giữ đúng honesty rules:
hành vi đã implemented phải link tới code/test/report; phần planned ghi rõ planned; số chưa đo
ghi rõ **chưa đo (not measured)**.

## 1. Architectural patterns (các quyết định thiết kế nổi bật)

| Pattern | Nơi cài đặt (where) | Trạng thái hiện tại | Bằng chứng (evidence) |
|---|---|---|---|
| Single source of truth + thin queue (Claim-Check) | PostgreSQL `runs`/`run_events`; Redis/RQ chỉ mang `run_id` | implemented | [design/001](design/001-runtime.md), [adr/001](adr/001-foundation-stack.md), `tests/integration/test_redis_rq.py` |
| Fault tolerance: claim, heartbeat, retry, event history, lease reaper | guarded transitions, backoff retry, `run_events`, `attempt_token` fencing + token-guarded heartbeat/terminal writes, lease-expiry reaper (backoff/fail/cancel) | partial — M3-T07/T08/T09 implemented (token fencing, lease reaper, zombie-worker rejection logged, no terminal); chaos recovery measurement thuộc M3-T15 | [adr/005](adr/005-recovery-fencing.md), `tests/unit/test_service.py`, `tests/integration/test_reaper_postgres.py` |
| Ephemeral execution: one container per attempt | `DockerSandboxRunner` tạo container non-root mới mỗi attempt và remove sau đó | implemented + inspect-tested | [adr/003](adr/003-sandbox-isolation.md), [reports/sandbox_security.md](../reports/sandbox_security.md) |
| Resource control + versioned output | bounded stdout/stderr refs với truncation flags, `Manifest` schema v1, CAS blobs, run limits | implemented cho phạm vi M1/M2 | `tests/unit/test_output_capture.py`, `tests/unit/test_workspace_manifest.py`, `tests/unit/test_blob_store.py` |
| Guarded concurrency + single terminal writer | `UPDATE ... WHERE row_version=? AND status=?`; runner trả facts, worker ghi terminal | implemented | `tests/integration/test_postgres_repository.py`, `tests/unit/test_worker.py` |
| Idempotent create bằng semantic fingerprint | `Idempotency-Key` scoped theo `agent_name` + canonical SHA-256 request hash | implemented | `tests/api/test_api.py`, `tests/unit/test_service.py` |
| Scheduler dedupe: advisory lock + deterministic trigger key | `scheduler/loop.py` (`pg_try_advisory_lock` + due-select `FOR UPDATE SKIP LOCKED`, batch tick), `scheduler/cron.py`, unique partial index `runs.trigger_key` | implemented cho M3-T02/T03 — DST fall-back 2 slot, spring-forward bỏ slot + warning, missed-slot warning | [adr/004](adr/004-trigger-identity-and-schedule.md), `tests/integration/test_scheduler_postgres.py` |
| Webhook trigger: HMAC + replay window + delivery-id dedupe | `api/webhooks.py` (`sign_webhook`, `verify_webhook_signature` dùng `hmac.compare_digest` + cửa sổ ±300 s, `webhook_trigger_key`), `WEBHOOK_SECRETS` JSON map, unique partial index `runs.trigger_key` | implemented M3-T04 | `tests/unit/test_webhooks.py`, `tests/api/test_webhooks_api.py`, `tests/integration/test_webhook_postgres.py` |
| Schedules CRUD + chat trigger variant | `api/schedules.py` + `service/schedules.py` (validate cron/timezone/input, compute/recompute `next_run_at`, filter `enabled`, 404/422), `POST /runs?trigger_type=chat` với `chat_trigger_key` hash theo agent (không lộ raw key) | implemented M3-T05 | `tests/unit/test_schedules.py`, `tests/api/test_schedules_api.py`, `tests/api/test_chat_trigger_api.py` |
| Event history cursor + SSE replay from durable events | `api/events.py` (`after_seq` exclusive pages, SSE `id: <seq>` + history JSON data, DB poll 300 ms, `: ping` 15 s, closes on terminal), `service/runs.py` + repo `list_events(after_seq=)` | implemented M3-T06; stream là presentation view, history/DB là source of truth | `tests/unit/test_events_sse.py`, `tests/api/test_events_api.py`, `tests/integration/test_postgres_repository.py` |
| Attempt-token lease fencing + token-guarded heartbeat | `service/runs.py` claim mint `attempt_token`/`lease_owner`/`lease_expires_at` (30 s), heartbeat 5 s + mọi transition guard token, migration `0003_m3_leases` | implemented M3-T07; reaper + zombie flow thuộc M3-T08/T09 | [adr/005](adr/005-recovery-fencing.md), `tests/unit/test_service.py`, `tests/integration/test_postgres_repository.py` |
| Lease-expiry reaper with guarded recovery branches | `service/reaper.py` (`Reaper.tick` cancel/fail/requeue + exponential backoff, events `run.recovered`/`run.retry_scheduled`, guard status+row_version+token+`lease_expires_at`), worker reaper thread sau `REAPER_ENABLED` | implemented M3-T08; zombie flow + chaos thuộc M3-T09/T15 | [adr/005](adr/005-recovery-fencing.md), `tests/unit/test_reaper.py`, `tests/integration/test_reaper_postgres.py` |
| Zombie-worker rejection: token-guarded finish miss logged, no terminal | `worker/worker.py` log `stale_worker_rejected` (run_id/attempt/worker_id/stage) khi heartbeat hoặc mọi finish guard trả 0 rows; outcome `stale`, không emit terminal event | implemented M3-T09 | `tests/unit/test_worker.py`, `tests/integration/test_zombie_postgres.py` |
| OTel span tree per attempt + traceparent qua RQ job metadata | `observability/tracing.py` (`Tracing` wrapper SDK, W3C traceparent, InMemory exporter cho test; optional OTLP HTTP khi `OTEL_ENABLED` + endpoint), `run.create`/`queue.enqueue` span ở API/webhook, RQ job meta `traceparent`, Worker `worker.claim` → `sandbox.execute` → `worker.complete`, migration `0004_m3_trace` thêm `runs.trace_id` | implemented M3-T10; Prometheus/JSON logs M3-T11/T12 | `tests/unit/test_tracing.py`, `tests/integration/test_redis_rq.py` |
| Prometheus metrics low-cardinality + `/metrics` + request-latency middleware | `observability/metrics.py` (`Metrics` registry, allowlist labels, design metric names, gauges từ DB), `api/metrics.py` `/metrics`, middleware method/route/status; hooks trong RunService/Reaper/Scheduler | implemented M3-T11; JSON logs M3-T12; `/metrics` hiện do API process phục vụ (worker/scheduler counters chưa scrape riêng trong compose) | `tests/unit/test_metrics.py`, `tests/api/test_metrics_api.py` |
| Structured JSON logs + event taxonomy scripted check | `observability/logs.py` (`JsonFormatter` required fields + redaction secrets/PII/Bearer/email, sanitized extras), structured extras ở worker/scheduler/reaper, `LOG_JSON` API/worker; `TAXONOMY_EVENTS` + test kịch bản success/retry/failure/timeout/cancel/reaper | implemented M3-T12; `run.heartbeat` reserved không append event | `tests/unit/test_logs.py`, `tests/unit/test_event_taxonomy.py`, `reports/m3-observability.md` |
| Fail-closed content-addressed workspace | manifest validation, preflight blob verify, staging restore, post-write hash check | implemented cho phạm vi M2 | `tests/unit/test_workspace_fixtures.py`, `reports/sandbox_security.md` |

### 1.1 Single source of truth + thin queue (Claim-Check)

PostgreSQL là **source of truth** (nguồn dữ liệu chuẩn) cho run state, transitions và event
history; Redis/RQ chỉ vận chuyển **run id** (**thin queue** — queue mỏng) và schedule retry. Redis
có thể restart hoặc mất job mà không mất run: state vẫn queryable trong PostgreSQL và dispatch có
thể reconcile từ các row bền vững (durable rows). Nhờ vậy queue cực nhẹ vì payload chỉ là
identifier, không phải run document hay log.

Trade-off: commit state và enqueue là **two-step** (hai bước). Nếu enqueue fail sau khi database
commit, API trả `503 queue_unavailable` và giữ lại row `queued` bền vững để reconcile thay vì giả
vờ run đã start. Automatic outbox/reconciliation scan được lên kế hoạch cho M3.

### 1.2 Fault tolerance: claim · heartbeat · retry · `run_events`

Mỗi transition đi qua **guarded update** (cập nhật có điều kiện) trên `status` và `row_version`,
nên stale hoặc duplicate worker tác động **zero rows** và không emit event mâu thuẫn. Transient
failure được retry bằng **deterministic exponential backoff** (backoff hàm mũ tất định) khi còn
attempt; exhaustion và permanent failure chỉ tạo đúng một terminal event. Bảng `run_events` có thứ
tự là **audit trail** (lịch sử kiểm tra) để operator trả lời vì sao một run đang queued,
retrying, blocked, failed hay timed out.

Boundary hiện tại: guarded lifecycle + **attempt-token fencing** (M3-T07) và **lease-expiry reaper**
(M3-T08) đã implemented — mỗi claim mint `attempt_token`, `lease_owner`, `lease_expires_at`
(TTL 30 s), heartbeat 5 s, mọi terminal/retry/cancel write của worker guard `attempt_token`
(stale attempt tác động 0 rows); reaper chạy theo `REAPER_TICK_SECONDS`, chọn
`lease_expires_at < now - grace` (10 s), requeue với backoff hoặc fail `lease_expired`/
cancel, và guard thêm `lease_expires_at` của candidate để không đè lên completion hay late
heartbeat (double-reaper/completion/heartbeat race tác động 0 rows). Zombie-worker flow test
và chaos measurement thời gian recovery thuộc M3-T09/T15 (ADR 005); hiện lease timestamps lấy
từ injectable clock (`SystemClock` production / `FakeClock` tests) nên clock skew worker-vs-DB
là limitation cần đo/ghi rõ ở M3 close.

### 1.3 Ephemeral execution: one container per attempt

Mỗi attempt được cấp một Docker container **mới** thay vì tái sử dụng container sống lâu dài. Nhờ
đó agent không thể thừa hưởng file, environment hay in-memory state từ attempt trước hoặc từ run
khác: workspace là bind mount thư mục staging riêng theo attempt dưới `STORE_DIR/tmp/ws-*` (chỉ host
path được expose, cleanup sau snapshot; helper chown trước/sau trên Linux), root filesystem là
**read-only**, và container bị remove sau attempt. Kết hợp với uid `10001:10001`, `--cap-drop ALL`, `no-new-privileges`, `network none`,
pids/memory/CPU/wall limits và **không bao giờ** mount Docker socket, cách này giữ rủi ro
**state leak** (rò rỉ trạng thái) và **cross-run contamination** (nhiễm chéo giữa các run) ở mức
thấp. Trade-off là startup latency và overhead mỗi attempt — xem §2.1.

### 1.4 Resource control: bounded output refs + manifest v1

Một workload nói nhiều hoặc độc hại không được làm cạn memory của worker hay đầy disk của host.
Cả hai pipe được **drain** (đọc xả liên tục) bởi reader threads, trong khi chỉ `output_bytes` đầu
tiên được persist; phần overflow được báo qua **truncation flags** trên output của run thay vì bị
giấu đi. Wall-clock expiry dùng **SIGTERM → grace period → SIGKILL** cho workload bỏ qua tín hiệu;
pids, memory, CPU và wall-clock giới hạn phần còn lại của container (workspace là thư mục host
riêng theo attempt, không giới hạn bằng tmpfs size).

Workspace state dùng **manifest schema** tất định với `schema_version` tường minh; version lạ,
entry không sorted/duplicate, path không an toàn và symlink target escape đều **fail closed**.
Version hoá manifest ngay từ đầu tạo chỗ để tiến hoá format theo hướng **backward compatibility**
(tương thích ngược) thay vì âm thầm đổi semantics. Nội dung file được **content-addressed** dưới
`blobs/sha256/<first2>/<full64>`; restore **pre-verify** blob, ghi vào **staging directory**,
verify size và hash của từng file sau khi ghi, rồi mới **swap** vào đích khi thành công. Output refs
hiện vẫn là **plain store paths** (`outputs/<run>/<attempt>/…`), chưa phải CAS blobs; thống nhất
chúng là cleanup tuỳ chọn trong tương lai, không phải yêu cầu correctness.

### 1.5 Các pattern bổ sung đáng chú ý

- **Single terminal writer** (một nơi duy nhất ghi terminal state): sandbox trả về **facts**
  (`exit_code`, `timed_out`, `oom_killed`, refs, `error`); worker map facts thành typed errors và
  là thành phần duy nhất ghi terminal run state. Timeout, OOM, non-zero exit, missing image và
  daemon outage đều có outcome riêng biệt trong event history.
- **Idempotency là semantic** (idempotent theo nội dung), không phải tra dictionary: replay cùng
  key phải khớp **canonical fingerprint** của agent name/version, input, timeout và attempts;
  replay giống hệt trả `200` và không re-enqueue, body khác trả `409`, còn unique constraint được
  kiểm chứng bằng concurrency test trên PostgreSQL thật.
- **Fail closed by default** (mặc định đóng khi lỗi): corrupt/missing blob, malformed manifest,
  escaping symlink, stale attempt và restore write failure đều raise lỗi và không để lại
  destination dở dang. Ngoại lệ duy nhất được báo cáo rõ là truncation trong output refs.

## 2. Production considerations và thách thức khi triển khai thực tế

Đây là các câu hỏi kỹ thuật chính cần xem lại trước khi vận hành hệ thống cho người dùng thật.
Không có mục nào trong section này là claim rằng repo hiện tại đã production-ready.

| Concern | Hiện trạng | Cần tăng cường gì cho real deployment | Trigger / tài liệu liên quan |
|---|---|---|---|
| Cold start latency | một Docker container mới mỗi attempt; latency khởi tạo container mỗi run **chưa đo (not measured)** trong repo này (không quote số tới khi có report) | benchmark startup vs execution vs workspace restore; cân nhắc warm container pool hoặc microVM (ví dụ Firecracker) nếu short-run latency bị startup dominate; cân nhắc chi phí isolation/reset của warm pool | M2/M3 benchmarks; revisit trigger trong [adr/003](adr/003-sandbox-isolation.md) |
| Docker isolation depth | default Docker container boundary với uid 10001, cap-drop ALL, no-new-privileges, read-only rootfs, per-attempt bind workspace `/work`, network none, limits; Docker daemon là trusted và chỉ worker nói chuyện với daemon | Docker chia sẻ host kernel. Với code hoàn toàn untrusted hoặc multi-tenant, chạy workload dưới hardened runtime như gVisor hoặc Kata Containers (hoặc microVM), thêm container-escape review và công bố threat model | [adr/003](adr/003-sandbox-isolation.md), [THREAT_MODEL.md](THREAT_MODEL.md) |
| Observability scope | bảng `run_events` + `/health/live`/`/health/ready` + OpenTelemetry traces (M3-T10) + Prometheus metrics `/metrics` low-cardinality (M3-T11) + JSON logs with redaction + event taxonomy (M3-T12) | instrument **tất cả các tier**, không chỉ API: FastAPI control plane, worker, Redis/RQ queue, PostgreSQL, Docker sandbox và workspace store; propagate `traceparent` qua RQ job metadata và correlate spans/logs/metrics theo `run_id` + `attempt`; phân biệt queue wait, container start, restore, execution, kill, snapshot và completion; Prometheus labels phải low-cardinality; redact secrets và coi tool output là untrusted khi ghi log | M3 ([design/003](design/003-scheduler-observability-recovery.md), [adr/007](adr/007-observability-standard.md)); đường dashed observability trong [architecture.md](architecture.md) chỉ là sketch, không phải final instrumentation scope |

### 2.1 Cold start latency

Tạo một container mới mỗi attempt mua được **isolation** và workspace sạch, nhưng phải trả giá
bằng **container startup time** ở mỗi run. Container startup có thể cộng thêm latency đáng kể (từ
vài trăm mili-giây tới vài giây tuỳ image availability, storage driver và host), nhưng repo này
**chưa đo (not measured)** phân phối cold-start của chính nó — benchmark M2 và load/chaos harness
M3 phải ghi lại trước khi quote bất kỳ con số nào.

Nếu startup đo được cho thấy nó dominate các short run, các lựa chọn là: giữ pinned image ấm trên
worker, dùng base image nhỏ, giảm thời gian workspace restore, hoặc thêm **warm pool** / microVM
sandbox (Firecracker). Warm pool đánh đổi độ sạch của isolation lấy latency: container phải được
**reset hoặc recreate an toàn** giữa các attempt để không có dữ liệu đi xuyên giữa các run. Revisit
trigger trong ADR 003 là "measured container startup dominates run latency on short runs" (startup
đo được chiếm ưu thế trong latency các run ngắn).

### 2.2 Docker isolation depth (mức độ cô lập của Docker)

Docker namespaces, cgroups và các control ở trên tạo ra một boundary thực tế cho nhiều workload,
nhưng container vẫn **chia sẻ host kernel**. Daemon là một privileged single-host dependency;
worker là client duy nhất của nó và agent container không bao giờ nhận Docker socket. Với
multi-tenant hoặc code hoàn toàn untrusted, hãy coi Docker là baseline và cân nhắc **gVisor**
(user-space kernel), **Kata Containers** (lightweight VM) hoặc **Firecracker** microVM để có
isolation mạnh hơn, rồi test lại throughput và startup cost. Repo hiện tại không claim isolation
chống được container escape và chưa có container-escape audit.

### 2.3 Observability scope — trace end-to-end cho một `run_id`

Architecture sketch vẽ observability gần API cho dễ đọc, nhưng vận hành thật cần telemetry từ mọi
tier. Một run phải trace được xuyên suốt: HTTP request → PostgreSQL commit → RQ enqueue → worker
claim → container start/exec/kill → workspace restore/snapshot → terminal event. Cụ thể:

- **Tracing:** một trace cho mỗi attempt, nối xuyên API, queue và worker bằng `traceparent` trong
  RQ job metadata; spans cho queue wait, claim, sandbox start, execute/terminate, workspace
  operations và completion; attributes gồm `run_id`, `attempt` và terminal outcome.
- **Metrics:** counters/histograms **low-cardinality** cho run states, retry reasons, queue wait,
  sandbox startup/execution latency, OOM/timeout counts, workspace restore/snapshot latency và
  store size — **không** dùng per-run id làm Prometheus labels.
- **Logs:** structured JSON logs từ API, worker, scheduler/reaper và sandbox wrapper mang
  `run_id`/`attempt`, với secrets và untrusted output được redact.
- **Health/readiness:** probes cho database và queue đã có; readiness của sandbox/workspace store
  và hành vi degradation cần được báo cáo tường minh.

M3-T10 đã implement tracing: một trace cho mỗi lần tạo run/attempt với span `run.create` →
`queue.enqueue` → `worker.claim` → `sandbox.execute` → `worker.complete`, `traceparent` đi qua
RQ job metadata và `runs.trace_id` lưu trên run row; fallback không có traceparent sẽ tạo trace
mới linked bằng `run_id`. M3-T11 đã thêm Prometheus metrics low-cardinality + `/metrics` +
request-latency middleware (labels allowlist, forbidden `run_id`/`attempt`/`tool_call_id`,
runtime gauges tính từ DB lúc scrape); M3-T12 thêm JSON logs có redaction (secrets/PII,
Bearer/key=value, email; required fields + extras sanitized) và event taxonomy check theo kịch
bản; báo cáo `reports/m3-observability.md` complete (còn limitation scrape metrics chỉ từ API
process, heartbeat cooperative và injectable-clock lease timestamp).

### 2.4 Các production concern khác cần giữ trong checklist

- **Post-commit dispatch window:** enqueue fail trả `503` và để lại row `queued` bền vững; cần
  automatic reconciliation/outbox scan sau khi Redis restart (M3).
- **At-least-once delivery:** duplicate RQ jobs là bình thường; claim guard ngăn double ownership,
  nhưng non-idempotent external side effects cần policy idempotency/compensation riêng khi có tool
  thật (M2/M4).
- **Secrets và egress:** chưa có secret injection hay egress allowlist (egress chỉ `none`); API
  chưa có authentication (giả định single trusted caller). Không expose compose stack ra public.
- **Workspace authorization:** content hash chứng minh integrity, không phải permission;
  cross-run access control là câu hỏi policy cho tool/model gateway (M4).
- **Platform limits:** Windows long paths (`MAX_PATH`) giới hạn một số tên file trong fixture;
  Docker daemon outage được map thành transient sandbox error; chưa có high availability hay
  multi-host scheduler.
- **Backup/rollback/migrations:** PostgreSQL migrations đã có (`alembic upgrade head`); backup,
  restore drill, rollback verification và SLO là deliverable M6 trước khi có release tag.

## 3. Update log

| Ngày | Thay đổi | Lý do / bằng chứng |
|---|---|---|
| 2026-12-17 | Khởi tạo design notes: architectural patterns (thin queue/Claim-Check, fault tolerance, ephemeral one-container-per-attempt, bounded output + manifest v1, single terminal writer, idempotency, fail-closed workspace), ba production challenges (cold start, Docker isolation depth, cross-tier observability) và các production concern khác | Tạo từ M1/M2 architecture review; liên kết tới `docs/architecture.md`, ADRs, `design/002` Spec vs reality và `reports/sandbox_security.md` |
| 2026-12-17 | Viết lại toàn bộ file bằng tiếng Việt, giữ nguyên technical terms tiếng Anh và giải thích xen kẽ sau dấu `:` | Theo yêu cầu owner; nội dung kỹ thuật, bằng chứng và link không đổi |
| 2026-12-17 | Ghi nhận pilot benchmark M2-T09 (1.500 file, 30% dupes, 3 reps, Windows/NTFS): cold `dedup_seq` 1.999/5.541 ms và `dedup_parallel` 988/3.412 ms (snapshot/restore) chậm hơn `copy` 710/656 ms và `tar` 126/428 ms; `incremental_warm` snapshot 437 ms nhanh hơn copy nhưng chậm hơn tar; 3/3 restore mỗi method verified byte-equivalent; chưa có speedup claim, packing chờ profile M2-T11 | Raw JSON `reports/local/t09-candidates-1500-30.json`; báo cáo `reports/snapshot_benchmark.md` (in progress); xác nhận lại: cold CAS trên NTFS chậm vì metadata/hash/verify chứ chưa phải bottleneck do thiếu parallel |
| 2026-12-20 | Ghi nhận profile M2-T11 (20.000 file, 30% dupes trong container Linux; cProfile + py-spy 0.4.4): hot path là pathlib + gọi `mkdir` lặp lại theo từng file (hashlib chỉ ~2,2%/5,1% cumulative), không phải hashing; đã cache tmp/shard/parent dirs và dùng string path trong `BlobStore.ingest_file`/verify/restore → cProfile snapshot 3,793→1,839 s (2,06x), restore 3,423→1,687 s (2,03x); hashing sau đó 4,2%/9,4%; packing **không adopt** trong M2 vì profile chỉ ra per-file I/O + verify/manifest validation chứ không phải inode metadata; chỉ xem lại nếu full 50k matrix cho thấy metadata chiếm ưu thế | Artifact local `reports/local/profile-20k-*.prof.txt`, `profile-20k-*-after.pyspy.raw`; báo cáo `reports/snapshot_benchmark.md` |
| 2026-12-20 | Ghi nhận full benchmark M2-T12 (20k/50k × dupes 0/30/70%, 5 reps, container Linux overlayfs): `tar` nhanh nhất cả snapshot lẫn restore; `incremental_warm` snapshot nhanh hơn `copy` ~31–35% nhưng chậm hơn `tar` ~4–5x; cold `dedup_*`/restore và parallel threads (chậm 2–2,5x) thua copy/tar; dedup bytes = unique bytes (giảm 70,5% so với copy ở 70% dupes/50k); **không đạt target 40–60% và không claim speedup** — giữ CAS vì integrity/dedup/manifest deterministic, packing vẫn excluded | Raw JSON `reports/local/bench-matrix/`; báo cáo `reports/snapshot_benchmark.md` (complete); cadence `verify first` được ghi rõ trong raw JSON + report |
| 2026-12-20 | Ghi nhận M2-T13/T14: `/work` chuyển từ tmpfs sang bind mount thư mục workspace riêng theo attempt (`STORE_DIR/tmp/ws-*`, chỉ host path được expose, cleanup sau snapshot; helper chown trước/sau trên Linux) để workspace sống sót sau container exit; `RUNNER=sandbox` nối vào Worker/API, manifest ref lưu ở `runs.output.workspace_out` (không cần migration); M1 integration suite chạy với `RUNNER=sandbox` trong CI; ADR 002/003 accepted; **M2 gate passed 14/14 tasks, 9/9 checks** | `src/agent_platform/sandbox/docker.py`, `worker/worker.py`, `api/schemas.py`, `tests/integration/test_sandbox_workspace.py`, `reports/sandbox_security.md`; 21 Docker integration + 209 non-integration tests local |
| 2026-12-20 | Ghi nhận M3-T01: migration `0002_m3_triggers` thêm `runs.trigger_key` (unique partial index `WHERE trigger_key IS NOT NULL`), `runs.schedule_id` FK tới bảng `schedules` mới (design 003 §5.3), `ScheduleRow` + domain `Run.trigger_key/schedule_id` + `TRIGGER_TYPES`, repo `find_by_trigger_key`/`TriggerKeyExists`; kiểm chứng upgrade/downgrade sạch trên PostgreSQL 16 (giữ nguyên run M1), unique partial index và schedules roundtrip; đồng thời sửa mô tả cũ `tmpfs /work` ở §1.3/§2 sang per-attempt bind workspace theo M2-T13 | `migrations/versions/0002_m3_triggers.py`, `tests/integration/test_migration_m3.py`, `tests/integration/test_postgres_repository.py`; local 36 integration + 214 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T02: scheduler package — parser 5-field POSIX + `next_cron_occurrence` theo IANA timezone + `cron_trigger_key` tất định (sha256 `cron|schedule_id|slot_utc_iso|agent_version`); `Scheduler.tick` dùng connection autocommit riêng lấy `pg_try_advisory_lock(SCHEDULER_LOCK_ID)`, due-select `enabled AND next_run_at <= now FOR UPDATE SKIP LOCKED LIMIT 20`, tạo 1 run/events mỗi slot (`trigger_type=cron`, `schedule_id`, `idempotency_key=trigger_key`), đẩy `next_run_at` sang slot kế tiếp sau `now` (overdue chỉ chạy slot đến hạn một lần, không burst), hấp thụ `trigger_key` đã tồn tại, commit rồi enqueue, unlock; `run_forever` worker role sau `SCHEDULER_ENABLED` (compose bật, default tắt); `Schedule` domain + repo create/get; thêm dependency `tzdata`. Hai scheduler instance đua nhau → đúng 1 run/slot; lock đang giữ → idle; trigger key sẵn có → không duplicate | `src/agent_platform/scheduler/`, `tests/unit/test_scheduler.py`, `tests/integration/test_scheduler_postgres.py`; local 43 integration + 239 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T03: `next_cron_occurrence` xử lý DST bằng cách kiểm tra cả fold 0/1 với round-trip local wall time, sắp xếp UTC instant theo thứ tự thời gian (giờ lặp fall-back = 2 slot) và bỏ qua wall time không tồn tại (spring-forward) rồi báo qua `on_skipped`; scheduler log `scheduler_skipped_nonexistent_local_slot` (schedule id/timezone/local slot) và `scheduler_skipped_missed_slots` (due slot/first skipped slot/next slot). Sửa test isolation: `migrations/env.py` giữ logger hiện có (`disable_existing_loggers=False`), migration test truncate bảng trước khi seed (BUG-014/015). Fall-back 05:30Z + 06:30Z = 2 run; spring-forward 02:30 local = 0 run ngày đó + warning; overdue 09:00→09:17 chỉ chạy slot 09:00 một lần + warning slot 09:05 bỏ qua | `src/agent_platform/scheduler/cron.py`, `loop.py`, `tests/integration/test_scheduler_postgres.py`; local 46 integration (chạy 2 lần liên tiếp) + 243 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T04: `POST /webhooks/{source}` với secret map từ `WEBHOOK_SECRETS` (JSON source -> secret; source lạ 404 trước khi kiểm chữ ký), cửa sổ timestamp ±300 s (`X-Timestamp` thiếu/sai/skew 401), `X-Signature: sha256=HMAC_SHA256(secret, timestamp + "." + raw_body)` so sánh bằng `hmac.compare_digest`, body là run-create JSON (`RunCreateRequest`; sai 422), `trigger_key` = `X-Delivery-Id` (1..128) hoặc `sha256("webhook|"+source+"|"+raw_body)`, replay giống hệt 200 / khác body 409, tạo run `trigger_type=webhook` và enqueue (queue lỗi 503 nhưng run vẫn queued); service `create_run` tra `trigger_key` + `_replay` kiểm trigger/type + nhánh race `TriggerKeyExists` | `src/agent_platform/api/webhooks.py`, `tests/api/test_webhooks_api.py`, `tests/unit/test_webhooks.py`, `tests/integration/test_webhook_postgres.py`; local 48 integration + 265 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T05: `POST/GET/PATCH /schedules` qua `ScheduleService` — tạo schedule validate cron/timezone/input/timeout/max_attempts, tính `next_run_at` sau clock (log cảnh báo DST nếu bỏ slot không tồn tại), list `{items, count}` lọc `enabled` sắp theo `next_run_at, id`, patch partial `{enabled, cron_expr, timezone}` recompute khi đổi biểu thức/timezone hoặc bật lại, no-op idempotent, 404 `schedule_not_found`, 422 `invalid_request`; repo thêm `list_schedules`/`update_schedule`; `POST /runs?trigger_type=chat` tạo run chat với `chat_trigger_key = sha256("chat|agent|idempotency_key")` scope theo agent để không lộ raw Idempotency-Key và không đụng unique toàn cục; cron/webhook qua `POST /runs` bị 422 | `src/agent_platform/api/schedules.py`, `service/schedules.py`, `api/app.py`, `tests/api/test_schedules_api.py`, `tests/api/test_chat_trigger_api.py`, `tests/unit/test_schedules.py`; local 49 integration + 289 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T06: cursor pagination `after_seq` (exclusive, seq tăng dần) trên `GET /runs/{id}/events`, repo SQL/memory lọc+đếm theo `seq > after_seq`, service validate after_seq >= 0 và cấm kết hợp offset (422), response echo `after_seq` + `count` = tổng filtered; SSE `GET /runs/{id}/events/stream` (`api/events.py`) validate run 404 + `Last-Event-ID` (thiếu/rỗng = 0, âm/không phải int = 422) trước khi stream, replay events theo seq, poll DB mỗi `SSE_POLL_MS` 300 ms, `: ping` mỗi `SSE_HEARTBEAT_SECONDS` 15 s, đóng sau terminal event hoặc khi run terminal và không còn event; injectable sleep/monotonic cho test không sleep thật; Settings sse fields + `.env.example` | `src/agent_platform/api/events.py`, `tests/unit/test_events_sse.py`, `tests/api/test_events_api.py`; local 50 integration + 307 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T07: migration `0003_m3_leases` thêm `runs.attempt_token` uuid, `lease_owner`, `lease_expires_at`, index `(status, lease_expires_at)`; claim mint UUID token + lease owner + expiry `now + LEASE_TTL_SECONDS` (30 s); service heartbeat (5 s, `HEARTBEAT_SECONDS`) gia hạn `lease_expires_at` + `heartbeat_at` chỉ khi đúng token; mọi write success/failure/timeout/retry/cancel của worker guard `attempt_token` và clear lease fields khi terminal/requeue; stale attempt heartbeat/complete tác động 0 rows kể cả khi trùng `row_version`; Worker dùng `service.heartbeat` theo `HEARTBEAT_SECONDS`; Settings heartbeat/lease + `.env.example`. Ruling: lease timestamps dùng injectable clock (`SystemClock`/`FakeClock`) như M1 thay vì SQL `now()`, ghi nhận clock-skew limitation cho M3 close | `migrations/versions/0003_m3_leases.py`, `src/agent_platform/service/runs.py`, `worker/worker.py`, `tests/unit/test_service.py`, `tests/integration/test_postgres_repository.py`; local 51 integration + 311 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T08: `service/reaper.py` — `Reaper.tick` chọn running có `lease_expires_at < now - REAPER_GRACE_SECONDS` (10 s); nhánh cancel_requested → cancelled, attempt >= max_attempts → failed `lease_expired`, còn lại → queued với exponential backoff `available_at=now+backoff(attempt)` và enqueue run id kèm delay; events `run.recovered` + `run.retry_scheduled`/`run.failed`/`run.cancelled`; guarded update thêm `attempt_token` + `lease_expires_at` equality của candidate nên reaper thứ hai, completion hoặc late heartbeat tác động 0 rows; repo `list_expired_leases`; Settings `REAPER_ENABLED/REAPER_TICK_SECONDS/REAPER_GRACE_SECONDS`; worker bật reaper thread khi enabled (compose bật, default tắt), log flags một lần, bỏ call startup heartbeat-recovery M1 khỏi worker entrypoint | `src/agent_platform/service/reaper.py`, `tests/unit/test_reaper.py`, `tests/integration/test_reaper_postgres.py`; local 56 integration + 322 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T09: Worker log cảnh báo `stale_worker_rejected run_id attempt worker_id stage` khi heartbeat token guard trả 0 rows (một lần/attempt, stage=heartbeat) và trên mọi nhánh finish stale (`complete_success`/`complete_failure`/`complete_timeout`/`schedule_retry`/`finish_cancelled`), outcome `stale`, không emit terminal event. Unit test lost-token-before-finish (cùng row_version, token đổi) + lost-heartbeat; integration 2 worker trên PG: worker-zombie giữ attempt 1 (không heartbeat), lease hết hạn → reaper requeue → worker-healthy thắng attempt 2, zombie tỉnh dậy finish với token cũ bị từ chối, log stale_worker_rejected, final SUCCEEDED attempt 2, 7 events chỉ một run.succeeded, không failed/timed_out | `src/agent_platform/worker/worker.py`, `tests/unit/test_worker.py`, `tests/integration/test_zombie_postgres.py`; local 57 integration + 324 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T10: thêm `observability/tracing.py` bọc OTel SDK (`Tracing` wrapper, no-op default, `create_tracing(exporter=...)` cho test, `tracing_from_settings` optional OTLP HTTP khi `OTEL_ENABLED` + endpoint) và helper W3C traceparent; API/webhook route mở span gốc `run.create` + con `queue.enqueue`; `RQQueue.enqueue` gắn current traceparent vào RQ job `meta` (cả enqueue_in delayed); `process_run_job` đọc job meta và truyền traceparent cho Worker; Worker span `worker.claim` → `sandbox.execute` → `worker.complete` với attributes `run_id`/`attempt`/agent/trigger/outcome, fallback tạo trace mới linked bằng run_id khi thiếu traceparent; migration `0004_m3_trace` thêm `runs.trace_id` lưu khi tạo run và expose trong `RunOut`; Settings `otel_enabled` + deps OTel + `.env.example`/compose | `src/agent_platform/observability/tracing.py`, `tests/unit/test_tracing.py`, `tests/integration/test_redis_rq.py`; local 58 integration + 330 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T11: `observability/metrics.py` `Metrics` với đủ tên metric thiết kế (`runs_created_total`, `runs_terminal_total`, `run_duration_seconds`, `queue_wait_seconds`, `run_attempts`, `stale_recoveries_total`, `oldest_queued_age_seconds`, `worker_heartbeat_age_seconds`, `worker_inflight_runs`, `api_request_duration_seconds`), label allowlist thấp (`trigger_type`/`status`/`error_class`/`outcome`/`method`/`route`/`status`, giá trị lạ → `other`/`unmatched`), cấm `run_id`/`attempt`/`tool_call_id`; gauges runtime tính từ repo (`oldest_queued_at`/`latest_running_heartbeat_at`/`count_running`) lúc scrape; `/metrics` plaintext Prometheus visible OpenAPI; HTTP request-latency middleware (route template, method, status); hook metrics trong RunService/Worker/Reaper/Scheduler; dependency `prometheus-client`. Tests: tên metric, label allowlist/forbidden, unknown collapse, line count <=350, scrape lifecycle counters/histograms + gauges + request latency, unmatched route bounded, OpenAPI `/metrics`, PG gauge queries. Limitation: `/metrics` phục vụ bởi API process; worker/scheduler/reaper counters chỉ share trong test injection, chưa scrape riêng trong compose | `src/agent_platform/observability/metrics.py`, `src/agent_platform/api/metrics.py`, `tests/unit/test_metrics.py`, `tests/api/test_metrics_api.py`; local 59 integration + 335 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T12: `observability/logs.py` JSON formatter với required fields `ts/level/component/event/run_id/attempt/msg/error_code`, redaction đệ quy key nhạy cảm (`password`/`secret`/`token`/`authorization`/`raw_body`/`body`/`input`/`email`...), Bearer/Basic, `key=value` secrets và email → `[REDACTED]`/`[REDACTED_EMAIL]`, extras sanitized; structured extras/event cho stale worker, scheduler dedupe/skip/enqueue/tick, reaper enqueue/tick và flag logs; `LOG_JSON` cho API (compose true/default false) và worker entrypoint JSON; `EV_HEARTBEAT` + `TAXONOMY_EVENTS` + test kịch bản success/retry/failure/timeout/cancel/reaper (mỗi transition đúng event type, terminal tối đa 1); hoàn tất `reports/m3-observability.md` (span tree, metrics sample 64 dòng/<=350 bound, log sample redacted, taxonomy table, limitations), reports 5/15 | `src/agent_platform/observability/logs.py`, `reports/m3-observability.md`, `tests/unit/test_logs.py`, `tests/unit/test_event_taxonomy.py`; local 59 integration + 341 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T13 load test (compose project agent-platform-m3: 1 API uvicorn, 1 RQ worker, PG16/Redis7, không đặt CPU/RAM limit; Windows 11 Pro host + Docker Desktop WSL2 16 vCPU/15.54 GiB; burst 30/50 POST /runs + 2 probe loop GET /runs & GET /runs/{id} bó sát; SSE wait terminal; work_seconds 0.25; seed 42; warmup 2): 0 HTTP errors, 30/30 và 50/50 run.succeeded; GET /runs p95 16,26/26,16 ms và GET /runs/{id} p95 13,61/23,27 ms đạt target <=150-200 ms; **POST /runs p95 469,31/695,40 ms MISS target** (ghi nhận trung thực, không claim đạt); queue wait p95 8,84/14,82 s, e2e p95 9,12/15,10 s do 1 worker tuần tự. Load harness phát hiện race SSE đóng stream thiếu terminal event (BUG-017) → sửa `api/events.py` drain thêm một vòng khi thấy run terminal + regression test; rerun sạch sau rebuild | `scripts/load_test.py`, `src/agent_platform/api/events.py`, `reports/load_test.md`, raw `reports/local/load-matrix.json`; local 59 integration + 347 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T14 event query bench (seed 42: 5.000 runs / 100.000 events; 1 heavy run 20.000 events + 4.999 run 16-17 events; statuses succeeded 3334/failed 833/queued 417/timed_out 416; host uvicorn API + PostgreSQL 16 container over localhost TCP; 60 iterations mỗi scenario, không đặt CPU/RAM limit, không chạy VACUUM ANALYZE thủ công): 0 lỗi; p95 events first page 8,259 ms, cursor page 6,906 ms, deep offset 18979 = 11,609 ms, deep cursor 18999 = 6,958 ms, filtered succeeded 8,070 ms, filtered failed 7,886 ms — **tất cả đạt target <200 ms**; EXPLAIN ANALYZE dùng `ix_run_events_run_seq` (event history/deep cursor; deep offset quét offset rows 2,203 ms) và `ix_runs_status_lease_expires` (filtered list + count; sort 1,172 ms) nên **không cần migration index mới**; ghi chú follow-up M6: index trùng trên run_events và composite `(status, created_at desc, id desc)` nếu bảng runs lớn. Deep offset chậm hơn cursor ~1,7x HTTP và ~100x EXPLAIN → cursor `after_seq` là đường phân trang sâu chuẩn | `scripts/seed_events.py`, `scripts/bench_event_query.py`, `reports/event_query.md`, raw `reports/local/event_query.json`; local 59 integration + 351 non-integration tests |
| 2026-12-20 | Ghi nhận M3-T15 chaos worker kill + zombie immunity: `scripts/chaos_worker.py` (compose 2 worker containers, `docker kill` worker đang chạy run, `docker pause` tạo zombie; poll run/events, ghi raw timeline, recovery so với target 60 s, kiểm tra zombie immunity, log stale guard; raw `reports/local/chaos-worker.json`). Hai lỗi thật lộ ra khi chạy chaos: BUG-018 — RQ `with_scheduler=True` chỉ worker thắng lock lúc startup mới chạy scheduler, worker kia không retry, lock TTL ~61 s; kill worker giữ lock làm retry job nằm ở ScheduledJobRegistry không được enqueue (~61 s) tới khi container restart → sửa bằng `RetryScheduler` thread trong mỗi worker (mỗi tick `RQScheduler.acquire_locks()`, tự rút TTL lock về 5 s bằng Lua atomic theo owner token, chỉ owner gọi `enqueue_scheduled_jobs()`; worker chạy `with_scheduler=False`; integration test failover); BUG-019 — `ScheduledJobRegistry.schedule` floor timestamp về giây nguyên nên retry job có thể chạy ~44 ms trước `available_at` DB, `claim` trả `None` và run kẹt `queued` mãi không còn job → sửa `ceil_schedule_time` trong `RQQueue.enqueue` dùng `enqueue_at` floor lên giây UTC kế tiếp (unit + integration test); import RQ ở top-level tránh deadlock import giữa thread/main. Clean rerun trên stack mới (`down -v`, 2 worker, work_seconds 10, lease TTL 30 s, grace 10 s, backoff 1 s, RetryScheduler tick 1 s/TTL 5 s): **worker_kill** kill 12:25:13.968Z → `run.recovered` 12:25:54.533Z = **40,565 s** (<60 s đạt), worker-2 nhận retry lock sau +4,454 s, attempt 2 bắt đầu +42,517 s, `run.succeeded` attempt 2 +52,862 s; **zombie_freeze** pause worker-2 12:26:07.539Z → recovered 12:26:47.889Z = **40,350 s**, worker-1 nhận retry lock +5,266 s, attempt 2 xong 12:27:00.216Z, thaw 12:27:00.329Z, zombie log `stale_worker_rejected` stage `heartbeat` và `complete_success`, events trước/sau thaw giống nhau, chỉ 1 terminal `run.succeeded` attempt 2; cả hai scenario pass toàn bộ checks; `reports/chaos.md` in progress (T16 Redis/duplicate/DB pending), reports 7/15 complete. Local 60 integration + 356 non-integration tests (351 passed, 5 skipped local); ruff clean. | `scripts/chaos_worker.py`, `src/agent_platform/service/retry_scheduler.py`, `src/agent_platform/service/queue.py`, `reports/chaos.md`, `tests/unit/test_queue_schedule.py`, `tests/unit/test_chaos_script.py`, `tests/integration/test_redis_rq.py`, `docs/bug_log.md` |
| 2026-12-20 | Ghi nhận M3-T16 Redis restart reconciliation + resilience chaos: thêm `service/reconciler.py` (`Reconciler.tick` quét run `queued` có `available_at <= now - RECONCILE_AGE_SECONDS`, hỏi `RQQueue.pending_run_ids()` các job đang chờ trong queue/scheduled registry — cố ý bỏ qua started jobs để zombie job cũ không che mất retry bị mất, rồi enqueue lại run thiếu job; an toàn nhờ claim guard at-least-once), repo `list_queued_before` SQL/in-memory, settings `RECONCILE_ENABLED=false` (compose true) / `RECONCILE_TICK_SECONDS=5` / `RECONCILE_AGE_SECONDS=30`, worker flag + thread; `scripts/chaos_resilience.py` (redis_restart, duplicate_scheduler, db_outage, poison) raw `reports/local/chaos-resilience.json`. Clean fresh-stack run (2 worker, RECONCILE_ENABLED=true, tick 5 s, age 30 s, không limit CPU/RAM, compose `agent-platform-m3`): **redis_restart** dừng 2 worker, tạo 4 run queued (LLEN=4), `docker kill` Redis rồi `docker start` (mất sạch job: LLEN 4→0), readiness 503 `queue=error` lúc outage (phát hiện ~4,21 s, probe latency 3,97 s), `/health/live` vẫn 200; start worker lúc 12:49:07.910Z, reconciler log 4 requeue lúc 12:49:33.837–.847Z (cutoff 12:49:03.833Z), cả 4 run `succeeded` attempt 1 đúng 1 lần (4 events/run), workers start→terminal **26,451 s**; **duplicate_scheduler** cả 2 worker bật scheduler, schedule `* * * * *` due 12:50:00Z → đúng **1** cron run tạo lúc 12:50:00.161Z (+200,7 ms), `trigger_type=cron`, có `trigger_key`, succeeded attempt 1, 1 started/1 succeeded, không extra sau 3 s grace; **db_outage** stop postgres 12:50:03.813Z → readiness 503 `database=error,queue=ok` lúc +4,30 s (probe latency 3,95 s), live vẫn 200, API/workers vẫn running; start postgres → ready 200 sau **0,444 s**, postgres healthy, run mới succeeded attempt 1; **poison** `max_attempts=2`, `work_seconds=30`: kill worker-1 ở attempt 1 lúc 12:50:12.849Z, recovered 12:50:53.217Z, attempt 2 start 12:50:55.107Z (+42,257 s) trên worker-2, kill worker-2 lúc 12:50:55.135Z, restart worker-1 → final `failed` `lease_expired` attempt 2 lúc 12:51:35.317Z, 8 events (created, queued, started1, recovered1, retry_scheduled1, started2, recovered2, failed2), không có attempt 3; tất cả checks pass; `reports/chaos.md` complete (T15+T16, reports 8/15). Ghi chú limitation: readiness phát hiện dependency lỗi mất ~4,2–4,3 s do probe chờ connection timeout; reconciliation dùng age 30 s + tick 5 s, không dùng RQ job-id equality. Local 61 integration + 364 non-integration tests (359 passed, 5 skipped local); ruff clean. | `src/agent_platform/service/reconciler.py`, `src/agent_platform/service/queue.py`, `scripts/chaos_resilience.py`, `reports/chaos.md`, `tests/unit/test_reconciler.py`, `tests/unit/test_chaos_resilience_script.py`, `tests/integration/test_redis_rq.py`, `docker-compose.yml`, `.env.example` |

### Cách cập nhật file này

1. Cập nhật **Status** / hàng trong bảng của section bị ảnh hưởng để khớp với code và reports.
2. Thêm một dòng vào [Update log](#update-log) gồm ngày, thay đổi và link bằng chứng (test,
   report, ADR hoặc bug id).
3. Chỉ thay estimate bằng số đã đo sau khi report tồn tại; nếu chưa đo, ghi rõ **chưa đo (not
   measured)**.
4. Nếu một design decision thay đổi, ghi vào ADR trước rồi link lại ở đây.
