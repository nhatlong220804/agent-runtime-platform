# runbook_exercise

| Field | Value |
|---|---|
| Report | `runbook_exercise` (M6 supporting evidence for T08, not one of the 15 gate reports) |
| Milestone | M6 |
| Status | `complete` (M6-T08: sections 1-8, 11-14; sections 9-10 rolled into `release_review.md` §1 at M6-T09) |
| Date | 2026-12-24 |
| Commit | M6-T08 working tree on top of `c2fea81` |
| Question | Do the operational commands in `docs/RUNBOOK.md` actually work against the delivered compose/kind/CI stacks, and what breaks? |
| Design | [docs/RUNBOOK.md](../docs/RUNBOOK.md); [design 006](../docs/design/006-production-delivery.md) §5 |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro, Docker Desktop 4.103.0 / Engine 29.10.2 / Compose v5.8.1, Python 3.12.10; kind v0.31.0 / Kubernetes v1.35.0 for §13; GitHub Actions runs `51566753118` & `51563984567` for §14 |
| Reproduce | `docker compose up -d --build`; follow `docs/RUNBOOK.md` §1-§15 (raw transcript `reports/local/m6_t08_runbook.log`, git-ignored) |
| Raw data | `reports/local/m6_t08_runbook.log`, `reports/local/m6_t08_pg.sql`, `reports/local/m6_t08_workspace.tgz` (git-ignored) |

## 1. Measured exercise results

| Section | The commands exercised | Observed |
|---|---|---|
| 1 Start/health | `docker compose up -d --build`; `ps`; curl `/health/live`, `/health/ready`, console `/healthz`, console `/api/health/live`; `scripts/smoke.py`; `--profile prometheus up -d prometheus` + `/api/v1/targets` | all six long-running services healthy; `migrate` Exited 0; new `workspace-init` Exited 0; live 200, ready 200 `{database: ok, queue: ok}`, console healthz 200 + proxy 200; smoke exit 0 (`events ok: created, queued, started, succeeded`, `console smoke: ok`); Prometheus target `agent-platform-api` `health=up` `http://api:8000/metrics` |
| 2 Queue backlog | stop `worker`; POST `/runs` (`echo` 0.1.0); `GET /runs?status=queued&limit=20`; psql queued query; start `worker`; poll run + events | worker stopped → run stayed `queued` (API `count=1` + psql row); start → `succeeded` attempt 1 in **2.75 s**, events `run.created, run.queued, run.started, run.succeeded`. Earlier back-to-back stop/start attempt left one run queued for 60 s until a second restart (see §3) |
| 3 Stale runs | psql `status='running' and lease_expires_at < now()`; curl `/runs/{id}/events?after_seq=0&limit=100` | stale query `0` rows on a healthy stack; events endpoint returned the four ordered events; `agent_platform.cli` does not exist (runbook command corrected) |
| 4 Workspace verify | `docker compose exec -T worker python -m agent_platform.workspace.verify --manifest ... --store ...` on a scratch snapshot | `ok entries=3 blobs=2 logical_bytes=9 unique_bytes=9`; unit tests cover tampered blob / missing blob / missing manifest → exit 1 with `corrupt:` |
| 6 PostgreSQL outage | stop postgres; poll ready/live; start postgres; poll ready | 503 `{"status":"degraded","checks":{"database":"error","queue":"ok"}}` at **3.97 s**; live 200; after start readiness 200 in **0.03 s**, postgres healthy |
| 7 Redis outage | stop redis; poll ready/live; start redis; poll ready; `ps` | 503 `queue=error` at **3.99 s**; live 200; after start readiness 200 in **0.02 s**; all six services healthy after 12 s |
| 8 Worker drain | `docker compose stop worker`; `ps -a worker` (Exited); `start worker`; wait health; chaos evidence | stop exited cleanly; start healthy; forced-kill recovery measured 40.565 s (M3) and 40.074 s (M6 nightly) — see `chaos.md`, `heavy_ci.md` |
| 11 Secret rotation | documentation review + test references | runbook corrected: API token authentication is not built, so old tokens are not rejected (was overclaimed); `WEBHOOK_SECRETS` map + provider key rotation are env/restart paths covered by tests; live rotation not exercised (declared gap) |
| 12 PostgreSQL backup/restore | pg_dump → scratch DB `agent_platform_restore` → restore → count compare → drop | dump 0.25 s / 36,957 bytes; restore 0.51 s; counts runs/events/alembic before & after **3,12,1 = match** |
| 12 Workspace backup/restore | scratch snapshot into `/data/workspace`; verify; tar backup; restore to `/tmp/runbook-restore`; verify restored | backup 0.20 s / 636 bytes; restore 0.18 s; verify original and restored both `ok entries=3 blobs=2 logical_bytes=9 unique_bytes=9` (host had to use binary-safe `cmd /c ... > file`; PowerShell text pipeline corrupts tar) |
| 13 Kubernetes | rebuild images; `kind create cluster`; load; `kubectl apply -k deploy/k8s`; exec into worker to write `/data/workspace` | steady state **51.9 s**, 7 pods Running/Completed, **0 restarts**, migrate 1/1; `kubectl exec` showed `id -u` 10001 and write/read of `/data/workspace/runbook_test.txt` succeeded after adding `fsGroup: 10001` |
| 14 CI/release | workflows already exercised in T06 | nightly `51566753118` 5/5 jobs success, release dry-run `51563984567` success (no release) |

## 2. Problems found and fixed

1. **Runbook commands referenced modules that did not exist.** §2/§3 used
   `python -m agent_platform.cli runs ...` and `--stale`; no `agent_platform.cli` module
   exists. Replaced with verified API + `psql` commands. §4 used `ws verify`; added a real
   `agent_platform.workspace.verify` CLI (`--manifest`, `--store`) with 2 unit tests and
   exercised it.
2. **Workspace named volume not writable by the non-root worker (compose).** First scratch
   snapshot failed `PermissionError: '/data/workspace/tmp'` (volume root-owned, image uid
   10001). Added one-shot `workspace-init` service (root, chowns `/data/workspace` to
   10001:10001) that `worker`/`diff-worker` wait for; compose config test updated. Recreated
   stack: `workspace-init` Exited 0, snapshot/verify/restore succeed.
3. **Workspace PVC ownership for the same reason in K8s.** Added `fsGroup: 10001` to
   worker/diff-worker pod securityContext; unit test updated; re-applied on kind and verified
   uid 10001 write.
4. **Runbook overclaimed API token rejection.** API authentication is not implemented in
   this release (single trusted caller); §11 now says rotation only changes the browser
   header and that API token rejection is not built; DB credential rotation marked manual /
   not exercised.
5. **Stale runbook command formatting in §8** (`up -d worker` → `start worker`, `ps -a`);
   corrected and exercised.

## 3. Limitations / anomalies

- **One unexplained queue delay after restart:** the first stop-worker → create-run →
   start-worker attempt (immediately after smoke) left the run queued 60 s; the worker log
   showed the RQ job dequeued at 11:14:59 and the reconciler re-enqueued the run at 11:15:29,
  with no completion log until the next restart at 11:16:17; the immediate rerun completed in
  2.75 s and could not be reproduced. Not fixed in T08; recorded as an open reliability
   observation for T09/T13 review (possible RQ worker/stop-start race, no evidence of
   duplicate execution; run history showed attempt 1 once).
- Sections 9-10 rollback drill were completed in M6-T09 (`reports/release_review.md` §1);
  the first real tag release remains for M6-T13.
- Live secret rotation (webhook secrets/provider key/DB password) not exercised; only
  documented and test-covered paths.
- M6-T08 changed compose (added `workspace-init`) and K8s (fsGroup) after the T01/T03 clean
  start timings; T01 clean-start report is annotated that the one-shot init service was added
  later and not re-timed. K8s was re-applied and measured (51.9 s).
- Backup/restore measured on a nearly empty local DB (3 runs/12 events) and 2-file scratch
  workspace; times are not extrapolated to production data sizes.
- Windows PowerShell `Set-Content -AsByteStream` pipeline corrupts binary tar; runbook gives
  the `cmd /c` form that works.
- `reports/local/` raw artifacts are git-ignored and local-only.

## 4. Decision

- Accept M6-T08 with the runbook now verified for sections 1-8 and 11-14; sections 9-10
  explicitly remain T09. Record `runbook_exercise.md` as supporting evidence and track the
  open worker-restart delay observation.

## 5. Gate checklist (M6-T08)

- [x] start/health/backlog/outage/recovery/backup commands exercised with observed outputs
- [x] every runbook section has a verification status row (§15)
- [x] discovered broken commands/overclaims fixed in code/docs (verify CLI, workspace-init,
      fsGroup, §2/§3/§11 corrections)
- [x] rollback drill recorded — M6-T09 (`release_review.md` §1)
