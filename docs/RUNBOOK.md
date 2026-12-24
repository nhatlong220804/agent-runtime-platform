# Runbook — Operating the Agent Runtime Platform

**Status:** verified in M6-T08/T09 — commands below were exercised on Windows 11 / Docker Desktop
4.103.0 / Compose v5.8.1 on 2026-12-24 unless a section says otherwise; per-section logs are in
`reports/runbook_exercise.md` (sections 1-8, 11-14) and `reports/release_review.md` §1 (sections
9-10 rollback drill), summarized in §15. The first real tag release is exercised separately at
M6-T13. Treat any command without a linked evidence line as unverified.

Compose service names assumed: `api`, `worker`, `diff-worker`, `postgres`, `redis`, `console`,
`migrate`, one-shot `workspace-init`, optional `prometheus` under profile `prometheus`.
Environment variables and defaults are listed in `design/006-production-delivery.md` §5.2.

## 1. Start / stop / health

```text
docker compose up -d --build                     # start everything (migrate job runs first)
docker compose ps                                # services and health states
curl -fsS http://localhost:8000/health/live      # api process alive
curl -fsS http://localhost:8000/health/ready     # 200 only when DB and queue are healthy
curl -fsS http://localhost:8088/healthz          # console static service alive (nginx)
curl -fsS http://localhost:8088/api/health/live  # same-origin proxy to the API
API_BASE_URL=http://localhost:8000 CONSOLE_BASE_URL=http://localhost:8088 python scripts/smoke.py
docker compose logs -f api worker                # structured JSON logs
docker compose --profile prometheus up -d prometheus   # optional scrape of api:8000/metrics on :9090
docker compose down                              # stop (volumes stay)
```

Compose healthchecks: `postgres` `pg_isready`; `redis` `redis-cli ping`; `api`
`GET /health/ready`; `console` `wget http://127.0.0.1:8080/healthz`; `worker` and
`diff-worker` run `python -m agent_platform.worker.healthcheck` with
`HEALTHCHECK_QUEUE=runs|diffs` (passes while an RQ registration for that queue exists in
Redis); `migrate` is healthy by exit 0 and gates `api`/`worker`/`diff-worker` start.
Named volumes: `pgdata`, `redisdata` (Redis AOF `--appendonly yes`), `workspace`
(`worker` `/data/workspace`, `STORE_DIR`), optional `prometheusdata`. `workspace-init` is a
one-shot root container that creates/chowns `/data/workspace` to `10001:10001` before
`worker`/`diff-worker` start (the app image runs as uid 10001 and cannot create files in a
fresh root-owned named volume). Restart policy for long-running services is `unless-stopped`;
`migrate` and `workspace-init` are `restart: "no"`.

Health interpretation:

| Result | Meaning | First response |
|---|---|---|
| live ok, ready 200 | healthy | none |
| live ok, ready 503 | dependency unhealthy (DB or queue) | check `postgres`/`redis` health, see §6/§7 |
| live fails | api process down | inspect `docker compose logs api`; restart service |
| worker/diff-worker `unhealthy` | RQ registration for `runs`/`diffs` missing in Redis | check Redis and `docker compose logs worker diff-worker`; restart the service (the healthcheck fails closed when Redis is unreachable) |

## 2. Queue backlog

Signals: `oldest_queued_age_seconds` rising; `queue_wait_seconds` p95 up; `worker_inflight_runs`
low or zero; workers repeatedly restarting.

```text
docker compose ps worker
docker compose logs --tail=200 worker
curl -fsS "http://localhost:8000/runs?status=queued&limit=20"
docker compose exec -T postgres psql -U agent -d agent_platform -c "select id, status, attempt, available_at from runs where status='queued' order by available_at limit 20;"
# reconciliation is automatic: a queued run older than RECONCILE_AGE without a live job is re-enqueued by run id
```

Verified (M6-T08): with `worker` stopped, created runs stayed `queued` in both the API and
psql output. One first back-to-back stop/create/start left the run queued for 60 s (the job
was dequeued and the reconciler re-enqueued it, but no completion was logged until the next
restart; see `reports/runbook_exercise.md` limitations). A repeat stop/create/start consumed
the queued run and reached `succeeded` attempt 1 in 2.75 s with events `run.created,
run.queued, run.started, run.succeeded`.

If workers are healthy and idle while runs stay queued → check Redis connectivity; a restarted
Redis keeps AOF-persisted jobs (compose default) and the reconciler re-enqueues durable
`queued` runs whose job was lost (e.g. after a non-AOF flush or crash before persistence).

## 3. Stuck or stale runs

```text
# list running runs whose lease has expired (the reaper's candidates)
docker compose exec -T postgres psql -U agent -d agent_platform -c "select id, status, attempt, lease_expires_at from runs where status='running' and lease_expires_at < now() order by lease_expires_at limit 20;"
# events for a run (replace <run_id>; pipe to jq if installed)
curl -fsS "http://localhost:8000/runs/<run_id>/events?after_seq=0&limit=100"
```

Verified (M6-T08): the stale query returned `0` rows on a healthy stack; the events endpoint
returned the four ordered events for the completed run (2.75 s restart test). There is no
`agent_platform.cli` module; use the API/psql commands above.

Expected automatic behaviour: reaper requeues with backoff while attempts remain, emits
`run.recovered` then `run.retry_scheduled`; at `max_attempts` it emits `run.failed` with
`lease_expired`. A run recovered repeatedly is a poison workload signal — inspect its input and
events before any manual intervention. Do **not** manually update status in the database.

## 4. Snapshot / workspace corruption

Signal: restore fails closed with a hash mismatch (`corrupt_blob`, `missing_blob`), or
`reports/` evidence shows `snapshot_corruption`.

- Never delete a manifest or blob to make an error disappear; first identify affected run ids and
  the blob hash from the error.
- Verify the store:
  `docker compose exec -T worker python -m agent_platform.workspace.verify --manifest /data/workspace/manifests/<run_id>/<attempt>.json --store /data/workspace`
  (prints `ok entries=N blobs=N logical_bytes=N unique_bytes=N`, exits 1 with
  `corrupt: <reason>` on a missing/tampered blob or bad manifest; verified in M6-T08 with a
  scratch snapshot `ok entries=3 blobs=2 logical_bytes=9 unique_bytes=9`).
- Restore from backup (copy of workspace directory + `pg_dump`) into a scratch volume/dir,
  verify with the same command, then re-run affected runs. Record what was lost and which
  runs were rerun.
- A failed restore is a correctness incident (S-10), not a retryable warning.

## 5. Policy / approval failures

Signals: `policy_unavailable` denials, `tool_denied`, `approval_expired`, `approval_stale`,
`rate_limited` spikes.

- Fail-closed is the designed behaviour: a policy-service error **denies** the privileged action.
  There is no override; fix the policy service and re-run the tool call or inform the owner.
- Approval stuck in `pending`: check expiry (default 24 h); after expiry the call is denied.
  An approval bound to an older `attempt_token` is `stale` — the tool call must be requested again
  under the new attempt. Do not edit approval rows in SQL.
- To disable a tool: `PATCH /policies/{id}` (disable) or mark its server unhealthy - record the
  change and who made it. Each PATCH inserts a new rule version and disables the previous row;
  create rules with `POST /policies` (conditions are validated literal JSON predicates).
- `require_approval` creates a pending approval row and moves the run to `blocked`
  (`approval.requested` event, lease released, `attempt_token` kept); the tool call is
  `awaiting_approval` and no provider call is made. Decide with
  `POST /approvals/{id}/decide` (`approve`/`deny` + actor + reason): identical repeats are
  idempotent; conflicting decisions return 409 `decision_conflict`; expired/old-attempt
  approvals return 409 `approval_expired`/`approval_stale`; `GET /approvals?status=pending`
  lists waiting work. An approve decision enqueues a resume job; the worker re-enters the same
  `attempt_token` at the persisted `step_cursor` (`run.resumed`), consumes the approval once and
  executes the pending tool call once; duplicate resume jobs are skipped. Expired/stale/replayed
  approvals deny and fail the resumed run with the reason code; changed arguments at the pending
  step are `replay_rejected` without consuming the approval. Do not edit approval rows or run
  state in SQL.
- Model budget overruns: `run_budgets.overruns` increments once per call whose known usage
  exceeds any token/cost limit (full usage is recorded; pre-check should refuse most overruns,
  post-accounting catches provider overrun). Rows with `tokens_unknown=true` have `cost_usd`
  NULL and do not change budget usage — never treat them as zero cost. `pricing_version` on each
  `model_calls` row names the pricing config used at call time.
- Model provider / gateway failures: inspect `model_calls` outcomes and `GET /runs/{id}/budget`.
  `budget_exceeded` with `called=false` was refused before the provider; `budget_exceeded` with
  `overrun=true` records the provider usage, withholds text and increments `overruns`;
  `tokens_unknown` has NULL cost and no budget delta; `provider_error` records a safe detail and
  no raw exception text. Provider URL/key come from env only (`MODEL_PROVIDER_URL`,
  `MODEL_PROVIDER_API_KEY`); rotate the key via env, never store it in DB/logs. Deterministic
  cost evidence: `scripts/model_cost_sample.py` (pricing `v1`, 8 scenarios, fake provider; no
  paid API call; report `reports/model_cost.md`). For a real provider, set pricing JSON,
  usage limits and env key, then verify `model_calls` shows provider usage or `tokens_unknown`.
- RAG workload tool failures (`search_policy`/`query_sql` through `RagToolAdapter`):
  `schema_invalid` is rejected before the adapter (query 1-512 chars, `k` 1..10, sql
  1-2048 chars); `query_rejected` means the read-only SQL guard refused the statement
  (write/DDL/multi-statement keyword, non-allowlisted table, bad LIMIT) and no data changed;
  `query_failed` is a SQLite execution error after the guard; `timeout` is the gateway or
  statement deadline (search 5 s, SQL 3 s; gateway default 10 s). The SQL tool opens SQLite
  `mode=ro` with an authorizer and allowlist - do not widen the allowlist during an incident
  without recording who changed it and why. The guard is adapted from `mcp-sql-agent` (MIT).
- Tool-call history and audit: `GET /runs/{id}/tool-calls` shows per-run call status, matched
  policy rule id/version/effect, latency and compact result summary (never raw arguments or
  output); `GET /audit?run_id=` shows sanitised audit rows (actor/run/attempt/action/tool/
  version/decision/reason_code/approval_id/latency/meta). Both return 404 `run_not_found` for
  unknown/malformed runs. Legacy sensitive meta is redacted at read time; `GET /audit` is
  unpaginated in M4, so scope it with `run_id` before exporting large histories.
- Version registry (M5): `agent_versions` rows are immutable (PostgreSQL trigger rejects
  UPDATE/DELETE); to change model/prompt/tools/settings create a new version instead of editing
  in SQL. Register via `POST /agents/{name}/versions` (duplicate version returns 409
  `version_exists`), inspect with `GET /agents/{name}/versions` or `GET /agent-versions/{id}`.
  `prompt_ref` is `sha256:<64 lowercase hex>` over the prompt text (the prompt text itself is
  not stored); each tool ref `{name, version}` must already exist in M4 `tool_definitions`, so
  discover tools first if the call returns 422 `tool_reference_unknown`.
- Fixture sets (M5-T03): seed the vendored golden v2 snapshot with
  `python scripts/seed_fixtures.py --subset all --name rag-golden-v2` (idempotent by content
  hash; `--dry-run` prints count/hash/sample names; `--path` loads another JSONL). The
  snapshot is a verbatim copy of `projects/02-rag-agent/eval/golden.jsonl` (150 questions,
  golden v2; the old 130-question note was v1). Create explicit sets with `POST
  /fixture-sets`; inspect with `GET /fixture-sets/{id}?limit=&offset=`. A set is immutable
  evidence: changing items creates a new set with a new hash; same items under another
  name/source keep the same hash. Downgrade
  `0010_m5_registry -> 0009_m4_budgets` drops only M5 tables and the nullable
  `runs.agent_version_id` column; M1-M4 run history is preserved.
- Diff jobs (M5-T04): `POST /diffs` returns 202 and queues the job on Redis/RQ queue
  `diffs`; the dedicated compose service `diff-worker` (`python -m
  agent_platform.diff.worker`, `DIFF_WORKER_ENABLED=true`) claims and runs it, while the
  normal `worker` service executes the base/candidate runs from queue `runs`. Poll `GET
  /diffs/{id}`: `queued` (waiting), `running`, `succeeded`, `failed`. `failed` with
  `base_run_failures`/`candidate_run_failures` means one side produced no succeeded run;
  `queue_unavailable` means run dispatch failed (job stays failed; check Redis/worker);
  pending runs past `wait_timeout_seconds` are cancelled and recorded as
  `base_timeout`/`candidate_timeout` exclusions, never silent zeros. Tune
  `DIFF_DEFAULT_WAIT_TIMEOUT_SECONDS` / `DIFF_POLL_INTERVAL_SECONDS`. If `diff-worker` is
  down, jobs remain `queued` and can be drained after restart; duplicate delivery of a
  terminal diff is skipped and stale `running` diffs are not auto-retried in M5-T04.
  M5-T05 paired results live on `diff_items`/`summary`/`provenance`: `answered`/`refused`/
  `failed`/`timed_out`/`cancelled`/`unknown` outcomes, flags `outcome_changed`, `new_failure`,
  `fixed_failure`, `latency_regression`, `cost_delta` and explanation codes; latency
  regression needs a completed pair with `delta >= max(50 ms, 20% of base)` and controlled
  concurrency; unknown cost/tokens stay null and make `cost_delta_sum`/`tokens_in_sum`/
  `tokens_out_sum` null with `unknown_cost_n`/`unknown_tokens_n` counting them (never zero).
  A missing/invalid terminal outcome is an explicit `invalid_outcome` exclusion; excluded
  rows never contribute to compared flags or deltas. `GET /diffs/{id}` returns persisted
  `exclusions`/`regressions`/`fixed_failures` (empty for pending/failed jobs without
  items); `GET /diffs/{id}/items?limit=&offset=&flag=` paginates ordered per-case rows with
  flag validation (422 on unknown flag/limit/offset); `GET /diffs/{id}/items/{fixture}`
  accepts fixture id or name and returns 404 `diff_item_not_found` when absent.
- Console (M5-T07..T11 + M5-T13 service): from `console/`, run `npm ci` then
  `npm run lint`, `npm run typecheck`, `npm test`, `npm run build`, `npm run e2e`
  (install Chromium once with `npx playwright install chromium`; CI uses `--with-deps`);
  `npm run dev` serves `http://127.0.0.1:5173`. The built static bundle reads runtime
  `/config.js` (`window.__CONSOLE_CONFIG__` with `apiBaseUrl` and optional `apiToken`)
  copied from `public/config.js`; replace it per deployment and never commit a token or
  bake one into the build. Missing/malformed config shows a configuration error screen.
  In compose the `console` service builds `console/Dockerfile` (Node 22 build stage running
  `npm run build`, which includes `scripts/check-bundle.mjs` scanning the bundle for
  connection strings/credentials/token literals and source for unsafe HTML APIs, then serves
  `dist/` from `nginxinc/nginx-unprivileged:1.27-alpine` as uid 101 on port 8080; published on
  host `8088`). At container start `40-console-config.sh` generates `/config.js` from
  `CONSOLE_API_BASE_URL` (default `/api`) and `CONSOLE_API_TOKEN` (default empty), escaped;
  never bake the token into the image. `nginx.conf` serves the SPA fallback, `no-store` for
  `/config.js`, immutable hashed `/assets/`, security headers, `/healthz`, and proxies `/api/`
  same-origin to `api:8000`. `scripts/smoke.py` `check_console` verifies `/healthz`, HTML
  shell, config, asset, proxy and forbidden patterns; CI `compose-smoke` runs it with
  `CONSOLE_BASE_URL=http://localhost:8088`. If the console is down, check
  `docker compose ps console` / `docker compose logs console`; if assets are stale, rebuild
  the image (`docker compose up -d --build console`). Removing the `console` service disables
  the UI without touching API behaviour.
  `/` redirects to `/runs`; `/runs` supports URL filters `status`, `agent`, `trigger`
  and `offset` with filter form, Previous/Next pagination and retry on error; `/runs/:runId`
  shows the run summary/failure class, a seq-ordered event timeline and compact tool calls
  with independent retryable error states; `/diffs` picks versions/fixture set/create
  diff and lists recent diffs; `/diffs/:diffId` shows pending/failed states,
  provenance/summary/regressions/exclusions, paginated items and per-case explanation.
  `npm run e2e` starts `e2e/server.mjs` on `127.0.0.1:4173`
  serving `dist/` and a seeded mock API (no backend required); `e2e/accessibility.spec.ts`
  runs axe WCAG A/AA scans and keyboard checks (manual checklist in
  `console/A11Y_CHECKLIST.md`; known limitations: no screen-reader manual session, no
  200%/320 px zoom pass yet, filter remount focus).
- Real two-version RAG compare (M5-T12): install the optional extra once with
  `pip install -e ".[dev,rag]"` and have a sibling `02-rag-agent` checkout (or set
  `RAG_PROJECT_PATH`). For a local real compare on Windows or to keep the RAG index cached
  across run jobs, start `worker` and `diff-worker` with `RUNNER=rag`,
  `RQ_SIMPLE_WORKER=true`, `DIFF_WORKER_ENABLED=true` (and `RAG_PROJECT_PATH` if not a
  sibling). Then run
  `python scripts/run_real_version_diff.py --base-url http://127.0.0.1:8000 --preregister reports/local/version_diff_preregistration.json --output reports/local/version_diff.json`.
  It reuses/creates the `rag-golden-v2-all` fixture set (150 questions), registers baseline
  `1.0.0` (`min_overlap=0.3`) and candidate `1.1.0` (`min_overlap=0.95`), pre-registers the
  expected direction before `POST /diffs`, waits for terminal status and pages all items
  plus sample explanations. Approximation caveat: run latency includes worker/RQ/DB overhead
  (about 20-100 ms per run; first run includes the ~7 s index build), so a single flagged
  `latency_regression` is not a performance conclusion; cost/tokens stay `unknown` because
  the extractive answerer makes no LLM calls. If a `running`/`queued` diff is left behind
  after restart it is not auto-retried in M5; run a new diff.
- Rate-limit responses (`rate_limited` spikes): default budget is 20 admitted calls per
  `(run, tool)` (`TOOL_MAX_CALLS_PER_RUN`); over-limit calls are denied with tool_call status
  `budget_exceeded`, audit decision deny/reason `rate_limited`, no provider invocation and no
  queue job. Investigate the run's tool-call history/audit for a looping agent rather than
  raising the limit blindly; the count check is best-effort per process (not a distributed
  quota), so a distributed incident requires reducing concurrency/agent loop at source.
- Prompt injection in tool output: `search_policy`/SQL results are untrusted data. The platform
  never derives policy, approvals or follow-on calls from result text; any follow-on tool call
  still needs its own matching policy rule and SQL guard. If an incident involves injected
  instructions in retrieved documents, rotate/remove the document, inspect that run's audit/
  tool-call history, and verify policy rules via `GET /policies`/rules state rather than
  trusting the result text. Regression evidence: `tests/adversarial/test_prompt_injection_workload.py`.

## 6. PostgreSQL outage

Signal: `/health/ready` 503 with `database=error`, API 503 `database_unavailable` for
writes/reads.

```text
docker compose stop postgres
curl -i http://localhost:8000/health/ready    # 503 {"status":"degraded","checks":{"database":"error","queue":"ok"}}
curl -i http://localhost:8000/health/live     # 200 {"status":"ok"}
docker compose start postgres
curl -i http://localhost:8000/health/ready    # 200
```

1. Check `docker compose ps postgres` and logs.
2. Restart the service; wait for ready 200.
3. Verify no runs were marked succeeded by a fallback path (none exists — there is no local
   fallback).
4. If the volume is corrupt: do not `down -v`; copy the volume for diagnosis first, restore from
   backup (§12), then verify run history.

Verified (M6-T08): degraded 503 observed 3.97 s after stop, live stayed 200; after
`docker compose start postgres` readiness returned 200 in 0.03 s and postgres became healthy.

## 7. Redis outage

Signal: `/health/ready` 503 with `queue=error`, `queue_unavailable` on enqueue.

```text
docker compose stop redis
curl -i http://localhost:8000/health/ready    # 503 {"status":"degraded","checks":{"database":"ok","queue":"error"}}
curl -i http://localhost:8000/health/live     # 200 {"status":"ok"}
docker compose start redis
curl -i http://localhost:8000/health/ready    # 200
```

1. Durable state is in PostgreSQL; history is not lost.
2. Restart Redis; workers can claim again. Compose runs Redis with `--appendonly yes`, so
   queued jobs survive a normal stop/start; a crash/flush without persistence loses dispatch
   and reconciliation re-enqueues queued runs (by run id, at least once).
3. Confirm queue wait recovers; record the incident timeline.

Verified (M6-T08): degraded 503 observed 3.99 s after stop, live stayed 200; after start
readiness returned 200 in 0.02 s and all six long-running services were healthy again.

## 8. Worker drain, forced kill, recovery

```text
docker compose stop worker          # graceful drain: gives workers their stop grace period
docker compose ps -a worker         # Exited (0) after warm shutdown
docker compose kill worker          # forced kill if needed
docker compose start worker         # restart with recoverer role; reaper picks up stale leases
docker compose ps worker            # Up ... (healthy) after healthcheck
```

- After a forced kill, expect `run.recovered` + `run.retry_scheduled` events; measure detection
  and recovery time from raw timestamps.
- A run that runs out of attempts is `failed` with `lease_expired`; it is not retried forever.

## 9. Rollback

1. Identify previous tag (compose: `APP_TAG=<previous>`; git: `git tag` / release notes).
2. Pin previous image tags for `api`, `worker`, `diff-worker`, `console` (and `migrate`/
   `workspace-init`) and recreate; both compose `build` and `image` use `APP_TAG`:

```powershell
# images must already exist locally (or be loaded from the release tarballs)
docker images --format "{{.Repository}}:{{.Tag}}" | Select-String "<previous>"
.\task.ps1 rollback -Tag <previous>     # APP_TAG=<previous> docker compose up -d --no-build
# Linux/macOS equivalent: make rollback TAG=<previous>
```

3. Wait until `api`, `console`, `worker`, `diff-worker` are healthy; verify `/health/ready`, then
   confirm run history is unchanged (counts and last run id before and after):

```powershell
curl.exe -sS http://localhost:8000/health/ready
$q = "select (select count(*) from runs) || ',' || (select count(*) from run_events) || ',' || (select id from runs order by created_at desc limit 1) || ',' || (select count(*) from alembic_version);"
docker compose exec -T postgres psql -U agent -d agent_platform -tAc $q
```

4. Apply the previous image without deleting run/audit history. If the current migration is
   forward-only, follow the release notes' forward recovery steps instead of downgrade.
5. Record the drill in `reports/release_review.md` with timestamps and observed state.

Verified (M6-T09; full timestamped log in `reports/release_review.md` §1): candidate
`v0.1.0-rc.2` → previous `v0.1.0-rc.1` via `.\task.ps1 rollback -Tag v0.1.0-rc.1` ready in
**7.91 s**; before/after counts `runs=1, run_events=4, alembic_version=1`, last run id
unchanged; `workspace.verify` absent on rc.1 (proves rollback), smoke on rc.1 succeeded
(`runs=2, run_events=8`); redeploy `.\task.ps1 rollback -Tag v0.1.0-rc.2` ready in **15.27 s**
with history unchanged and `workspace.verify` present again. A first rollback attempt hit
BUG-025: a fresh Windows worktree checkout gave the console shell script CRLF so console
restarted (exit 127); `.gitattributes` now pins `*.sh text eol=lf` and console was rebuilt.
The Makefile target mirrors the task target but was not run locally (`make` not installed here).

## 10. Rollback drill checklist (M6)

- [x] note current image tag + git tag; note run count and last run id + event count
  (rc.2 vs rc.1; `runs=1, run_events=4`, last id `155ae839-...`, `alembic_version=1`)
- [x] deploy previous tag; wait for readiness; curl `/health/ready` (7.91 s after console
  image rebuilt; 200 `database=ok, queue=ok`)
- [x] rerun the count query; confirm unchanged; take one smoke run (`runs=1, run_events=4`,
  same last id; smoke run `9f91465f-...` succeeded -> `runs=2, run_events=8`)
- [x] record timestamps (start, ready, verified), observed state, and anything surprising
  (`reports/release_review.md` §1; BUG-025 Windows CRLF console checkout)
- [x] deploy the new tag again (or leave previous per decision) and record which is live
  (rc.2 redeployed in 15.27 s; history unchanged; rc.2 live at end)

## 11. Secret rotation

- Rotate values in the deployment environment/secret store (never in the repo, never in audit).
- Restart the consuming service; verify logs do not contain the old value.
- Webhook HMAC secrets (`WEBHOOK_SECRETS` JSON map): rotate source and API env together,
  restart `api`; signatures made with the old secret return 401 after restart. Note the
  overlap window if any.
- Model provider key (`MODEL_PROVIDER_API_KEY`): update env, restart `worker`/`api`; keys are
  never stored in DB or logs.
- Console `CONSOLE_API_TOKEN`: only generates runtime `/config.js` (value sent as bearer when
  API authentication exists). API token authentication is **not implemented** in this release
  (single trusted caller, see README limitations), so the old token is not rejected by the API;
  rotating it only changes what the browser sends.
- PostgreSQL credentials: update the compose env/Secret (never log `DATABASE_URL`), recreate
  `postgres` with `POSTGRES_PASSWORD` changed and update `DATABASE_URL` for `api`/`worker`/
  `diff-worker`/`migrate` together. M6 has no automated secret store; change is manual and
  recorded. Not exercised live in M6 (documented gap).

## 12. Backup and restore (M6)

- What to back up: PostgreSQL (`pg_dump`), workspace store directory (blobs + manifests), the
  `.env`/secret names (values in the secret store, not here).
- Plan: schedule, retention, a tested restore into a scratch volume/database at least once in
  M6, recorded time to restore.
- A restore that succeeds but is not hash-verified is not a restore.

```powershell
# PostgreSQL backup + scratch restore (from host)
docker compose exec -T postgres pg_dump -U agent -d agent_platform | Set-Content -Encoding utf8 reports\local\pg.sql
docker compose exec -T postgres psql -U agent -d postgres -c "create database agent_platform_restore;"
Get-Content -Raw reports\local\pg.sql | docker compose exec -T postgres psql -U agent -d agent_platform_restore -v ON_ERROR_STOP=1 -q
docker compose exec -T postgres psql -U agent -d agent_platform_restore -tAc "select (select count(*) from runs), (select count(*) from run_events), (select count(*) from alembic_version);"
docker compose exec -T postgres psql -U agent -d postgres -c "drop database agent_platform_restore;"

# Workspace store backup + scratch restore + hash verification
docker compose exec -T worker python -m agent_platform.workspace.verify --manifest /data/workspace/manifests/<run_id>/<attempt>.json --store /data/workspace
cmd /c "docker compose exec -T worker tar czf - -C /data/workspace . > reports\local\workspace.tgz"
docker compose exec -T worker sh -c "rm -rf /tmp/restore && mkdir -p /tmp/restore"
cmd /c "docker compose exec -T worker tar xzf - -C /tmp/restore < reports\local\workspace.tgz"
docker compose exec -T worker python -m agent_platform.workspace.verify --manifest /tmp/restore/manifests/<run_id>/<attempt>.json --store /tmp/restore
```

Verified (M6-T08): pg_dump 0.25 s / 36,957 bytes, restore 0.51 s, counts before/after both
`3,12,1` (runs, events, alembic_version) and matched; workspace backup 0.20 s / 636 bytes
(scratch snapshot of 2 files + 1 dir), restore 0.18 s, verify original and restored both
`ok entries=3 blobs=2 logical_bytes=9 unique_bytes=9`. Backup files are local test artifacts
(`reports/local/` is git-ignored); no production data existed.

## 13. Kubernetes (kind single node, dev-grade)

```powershell
kind create cluster --name agent-platform
docker build -t agent-platform:local . ; docker build -t agent-platform-console:local console
kind load docker-image agent-platform:local agent-platform-console:local --name agent-platform
kubectl apply -k deploy/k8s                     # make k8s-apply / .\task.ps1 k8s-apply
kubectl -n agent-platform get pods,jobs,svc,pvc
kubectl -n agent-platform logs job/migrate      # alembic upgrade head output
kubectl -n agent-platform port-forward svc/api 18000:8000
kubectl -n agent-platform port-forward svc/console 18088:8080
# run smoke with API_BASE_URL=http://127.0.0.1:18000 CONSOLE_BASE_URL=http://127.0.0.1:18088
kubectl delete -k deploy/k8s                    # make k8s-delete
```

- Pods: `postgres-0`, `redis-0` (StatefulSets with PVCs `pgdata-postgres-0`,
  `redisdata-redis-0`), `migrate` Job (initContainer waits for postgres:5432, then
  `alembic upgrade head`), `api`, `worker`, `diff-worker` (initContainer waits until Alembic
  revision reaches head; probes: api `/health/live` + `/health/ready`, console `/healthz`,
  worker/diff-worker exec `python -m agent_platform.worker.healthcheck` with
  `HEALTHCHECK_QUEUE=runs|diffs`), `console` (NodePort 30088 -> 8080), shared PVC `workspace`
  at `/data/workspace`.
- Re-verified after M6-T08 (`fsGroup: 10001` on worker/diff-worker): fresh kind apply reached
  steady state in 51.9 s with 0 restarts, migrate 1/1; `kubectl exec` into worker showed
  `id -u` 10001 and successful write/read of `/data/workspace/runbook_test.txt`
  (`ls -ld /data/workspace` mode `drwxrwxrwx root root` from local-path).
- Security: app/migrate/console pods run non-root (`10001:10001` / `101:101`), seccomp
  RuntimeDefault, drop ALL capabilities, read-only rootfs for app pods (console is not
  read-only: entrypoint writes `config.js`, nginx writes caches). Requests/limits: api/worker/
  diff-worker 100m/192Mi request, 500m/512Mi limit; postgres 100m/128Mi + 500m/512Mi; redis
  50m/64Mi + 250m/256Mi; console 25m/32Mi + 200m/128Mi.
- Secrets: `agent-platform-secrets` is generated by kustomize from `deploy/k8s/secret.env.example`
  (dev-only demo credentials, never production values). Replace with a real Secret out-of-band
  for shared clusters.
- Limitations: single-node kind only (k3s untested), no NetworkPolicies/Ingress/TLS/PDB,
  local-path storage, worker still uses the inert default `EchoRunner` (no Docker socket or
  sandbox runner in K8s), `:local` images loaded via kind.

## 14. CI heavy harness and release

```powershell
gh workflow run nightly.yml --ref main                 # G6: benchmark, load, chaos, e2e, summary
gh run list --workflow nightly.yml --limit 1
gh run watch <run-id> --exit-status
gh run download <run-id> -n nightly-summary -D reports/local/nightly
gh workflow run release.yml --ref main -f note="dispatch validation"   # dry-run build, no release
gh release list                                        # tag v* push creates the release
```

- Nightly (cron `17 2 * * *` + dispatch): artifacts `nightly-benchmark` (6 JSON),
  `nightly-load`, `nightly-chaos` (worker + resilience), `nightly-summary`; e2e artifact is
  only produced when Playwright has failures/retained traces. Heavy results are informational
  on shared runners, not PR gates.
- Release: `push` tag `v*` verifies `reports/final_verification.md` and
  `reports/release_review.md`, builds `agent-platform:<tag>` and
  `agent-platform-console:<tag>`, saves tarballs + `SHA256SUMS` + `release_notes.md`, and runs
  `gh release create <tag> ... --verify-tag`. Dispatch is a dry-run validation only.
- First real release creation is the `v0.1.0` tag at release close (M6-T13); nightly evidence
  is in `reports/heavy_ci.md`.

## 15. Verification log (M6-T08)

Detailed outputs: `reports/runbook_exercise.md`; raw log `reports/local/m6_t08_runbook.log`
(git-ignored). Status per section:

| Section | Verified? | Evidence summary |
|---|---|---|
| 1 Start/health | yes | live 200, ready 200 DB/queue ok, console `/healthz` 200 + proxy `/api/health/live` 200, smoke exit 0 (`smoke: ok`, `console smoke: ok`), Prometheus target `agent-platform-api` up at `http://api:8000/metrics`; workspace-init/migrate exit 0 |
| 2 Queue backlog | yes | worker stopped → run `queued` (API + psql), start worker → `succeeded` attempt 1 in 2.75 s, 4 ordered events; one earlier stop/start wait 60 s not reproduced (limitation) |
| 3 Stale runs | yes | stale query `0` rows on healthy stack; events curl returns ordered items (no `agent_platform.cli` exists; commands corrected) |
| 4 Workspace corruption | yes | `python -m agent_platform.workspace.verify` (new module + 2 unit tests) prints `ok entries=3 blobs=2 logical_bytes=9 unique_bytes=9`, exits 1 `corrupt:` on tampered/missing blob |
| 5 Policy/approval/audit/diff/console prose | yes (by tests/reports) | commands embedded in prose are M4/M5 features verified by `reports/policy_adversarial.md`, `reports/model_cost.md`, `reports/version_diff.md`, `reports/console_e2e.md`, `scripts/seed_fixtures.py --dry-run`; no new code in T08 except workspace verify |
| 6 PostgreSQL outage | yes | 503 `database=error` after 3.97 s, live 200, recovered 200 in 0.03 s, postgres healthy |
| 7 Redis outage | yes | 503 `queue=error` after 3.99 s, live 200, recovered 200 in 0.02 s, all services healthy |
| 8 Worker drain/kill | yes (drain/restart) | `ps -a` Exited after stop, start → healthy; kill recovery measured in `reports/chaos.md` (40.565 s) and `reports/heavy_ci.md` (40.074 s) |
| 9-10 Rollback | yes (M6-T09) | rc.2 → rc.1 ready 7.91 s, ready 200/console 200, history `1,4,last id,alembic=1` unchanged, rc.1 smoke succeeded (`2,8`), rc.2 redeploy 15.27 s, history unchanged; verify CLI absent on rc.1/present on rc.2; BUG-025 CRLF fixed; Makefile target not run (no local make) |
| 11 Secret rotation | partial (documented) | code paths for `WEBHOOK_SECRETS`/model key verified by tests; API token rejection claim removed (auth not built); live secret rotation not exercised (gap recorded) |
| 12 Backup/restore | yes | pg_dump 0.25 s/36,957 B, restore 0.51 s counts `3,12,1` match; workspace backup 0.20 s, restore 0.18 s, verify ok both sides |
| 13 Kubernetes | yes | re-applied on kind after fsGroup fix: 51.9 s steady, 0 restarts, migrate 1/1, worker uid 10001 writes `/data/workspace`; k3s untested |
| 14 CI/release | yes | nightly `51566753118` all 5 jobs success + artifacts; release dry-run `51563984567` success no release (tag release at T13) |

---

**Verification status:** verified sections as listed in §15; the real tag release remains for
M6-T13. Reports that executed sections: `reports/runbook_exercise.md` (T08),
`reports/release_review.md` §1 (T09), `reports/clean_start.md`, `reports/chaos.md`,
`reports/heavy_ci.md`, `reports/k8s_apply.md`.
