# console_e2e

| Field | Value |
|---|---|
| Report | `console_e2e` |
| Milestone | M5 |
| Status | `complete` |
| Date | 2026-12-24 |
| Commit | `81fefb5` (M5-T11) + M5-T13 working tree |
| Question | Do run list, timeline and diff work in Playwright incl. states and a11y basics? |
| Design | [design/005-version-diff-console.md](../docs/design/005-version-diff-console.md) §5, §7 |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |
| Environment | Windows 11 Pro, Node 26.13.0 / npm 11.20.0 locally (CI Node 22), Playwright Chromium headless, Vite 7.3.1, React 19, TypeScript 5.9, Vitest 5.4.4; local Docker Desktop 4.103.0 / Engine 29.10.2 for compose |
| Reproduce | `cd console; npm ci; npm run lint; npm run typecheck; npm test; npm run build; npm run e2e`; compose: `docker compose up -d --build` then `API_BASE_URL=http://localhost:8000 CONSOLE_BASE_URL=http://localhost:8088 python scripts/smoke.py` |
| Raw data | Playwright/Vitest/build output is terminal-only (no JSON artifact committed); this report records the measured totals |

## 1. Measured

### Toolchain gates

| Gate | Command | Result |
|---|---|---|
| Lint | `npm run lint` (`eslint .`) | clean, exit 0 |
| Typecheck | `npm run typecheck` (`tsc --noEmit`) | clean, exit 0 |
| Unit/component | `npm test` (`vitest run`, jsdom) | **8 files, 45 tests passed** |
| Production build + bundle scan | `npm run build` (`tsc --noEmit && vite build && node scripts/check-bundle.mjs`) | build ok; `dist/index.html` 0.50 kB (0.30 gzip), `dist/assets/index-C7lDM8Y7.css` 7.77 kB (2.10 gzip), `dist/assets/index-CCXoqKZ9.js` 309.53 kB (93.67 gzip); `bundle scan ok: 4 dist files, 28 source files, 0 secret/HTML findings` |
| E2E | `npm run e2e` (Playwright Chromium against `e2e/server.mjs`) | **22 passed (5.0 s)** |

`npm run e2e` starts a deterministic Node harness (`console/e2e/server.mjs`) on
`127.0.0.1:4173` serving `dist/`, a runtime `/config.js` pointing at `/api`, and a seeded
in-memory mock REST API (runs, run detail, events, tool calls, agent versions, fixture sets,
diffs, diff items). No database, Redis, Python server or real network is needed; tests wait on
rendered text/API-driven state, not fixed sleeps. CI `lint-test` installs Chromium and runs the
same gates/Playwright tests.

### Playwright coverage (22 tests)

| Spec | Tests | Scenarios demonstrated |
|---|---|---|
| `e2e/runs-list.spec.ts` | 5 | list renders status text (not colour only), agent/trigger/counts/pagination; URL-synced filters apply/reset; empty state is distinct from loading/error; API error shows an alert and Retry recovers; hostile agent names are rendered as text, never HTML |
| `e2e/run-detail.spec.ts` | 4 | shuffled event pages are rendered strictly ordered by `seq`; compact tool calls shown with raw result/run output absent; partial timeline failure keeps the run summary and tool calls visible, then Retry recovers; unknown run shows an error state and `Back to runs`; keyboard Tab/Enter navigation works |
| `e2e/diff-flow.spec.ts` | 3 | create flow (pick versions/fixture/concurrency) -> pending -> auto-poll result, open and close per-case explanation; failed diff shows `error_code` without summary/items, back to list; flag filter + pagination |
| `e2e/accessibility.spec.ts` | 10 | axe WCAG 2 A/AA + 2.1 A/AA scans on `/runs`, `/runs/:id`, `/diffs`, `/diffs/:id`, run error, partial-failure and failed-diff states, plus dark-scheme runs and diff detail: **0 violations**; all status badges have label + glyph; keyboard-only filter/apply/reset and pagination; diffs focus order; keyboard open/close of case explanation and timeline retry |
| **Total** | **22** | all green locally and in CI `lint-test` |

Loading, empty, error and partial states are distinct DOM states asserted in the component
tests and Playwright specs (e.g. run-detail partial failure, runs-list empty vs error, diff
pending/failed with `error_code`); no binary screenshots/GIF are committed — the reproducible
evidence is the 22-test Playwright suite against the seeded harness.

### Accessibility basics (axe + manual checklist)

- Automated scans: WCAG 2.0/2.1 A and AA rules via `@axe-core/playwright` over all primary
  routes, error/partial/failed states and dark colour scheme — **0 violations** in every scan.
- Non-colour status cues: all seven run statuses render a visible text label **and** a glyph
  plus tone; tested directly.
- Keyboard: skip link, native links/buttons with visible focus, filters/apply/reset,
  pagination, diff creation, case explanation open/close, timeline retry and `Back to runs`
  are operable from the keyboard; Playwright asserts focus order and Tab/Enter paths.
- Manual checklist recorded in [`console/A11Y_CHECKLIST.md`](../console/A11Y_CHECKLIST.md):
  labels/names, landmarks, focus order, visible focus, keyboard operation, light/dark
  contrast, non-colour status cues, error context, tables, untrusted text handling. Known
  limitations: no screen-reader manual session, no 200%/320 px zoom pass yet, filter-form
  remount returns focus to the first control; no keyboard trap.

### Console compose service and smoke

| Item | Evidence |
|---|---|
| Image | `console/Dockerfile`: multi-stage `node:22-alpine` build (`npm ci`, `npm run build` incl. bundle scan) -> `nginxinc/nginx-unprivileged:1.27-alpine`, runs as uid/gid 101, static files under `/usr/share/nginx/html`, only `/healthz` and port 8080 |
| Runtime config | `console/docker-entrypoint.d/40-console-config.sh` generates `/usr/share/nginx/html/config.js` at container start from `CONSOLE_API_BASE_URL` (default `/api`) and `CONSOLE_API_TOKEN` (default empty), JSON-escaped; no token is baked into the image or build |
| nginx | `console/nginx.conf`: SPA fallback to `index.html`; `/config.js` served `Cache-Control: no-store`; `/api/` proxied same-origin to `http://api:8000/`; hashed `/assets/` cached immutable; `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`; `/healthz` returns 200 |
| Compose | `docker-compose.yml` service `console` builds `./console`, port `8088:8080`, `CONSOLE_API_BASE_URL=/api`, `CONSOLE_API_TOKEN=""`, `depends_on: api (service_healthy)`, healthcheck `wget -qO- http://localhost:8080/healthz` |
| CI smoke | `.github/workflows/ci.yml` `compose-smoke`: waits for `http://localhost:8000/health/ready` and `http://localhost:8088/healthz`, then runs `scripts/smoke.py` with `CONSOLE_BASE_URL=http://localhost:8088` |
| Smoke assertions | `scripts/smoke.py` `check_console` verifies `/healthz` = `ok`, `/` has `#root` + `/config.js` + built JS asset, `/config.js` has `window.__CONSOLE_CONFIG__`, `apiBaseUrl: "/api"` and empty `apiToken`, the built asset is served, `/api/health/live` through the console proxy returns `status: ok`, and config + bundle contain none of the forbidden patterns (postgres/redis URLs, compose credential, test runtime token literal, `CONSOLE_API_TOKEN`, hard-coded bearer tokens) |
| Local run (2026-12-24) | `docker compose up -d --build`: all services up (api/postgres/redis healthy, worker, diff-worker, console); `scripts/smoke.py` exit 0: API create/replay/worker/events ok + `console smoke: ok http://localhost:8088`; `GET /` 200, SPA route `/diffs/abc` 200, proxied `/api/health/live` 200; `/config.js` served `apiBaseUrl: "/api", apiToken: ""` |
| CI | `lint-test` (lint, typecheck, Vitest, build+bundle scan, Chromium e2e) and `compose-smoke` green on push |

### Bundle secret/content scan

- `console/scripts/check-bundle.mjs` is part of `npm run build` (and therefore CI): scans
  `dist/**/*.{js,html,css}` for PostgreSQL/Redis connection strings, the compose DB credential
  `agent:agent@`, `runtime-token`, `CONSOLE_API_TOKEN`, and hard-coded `Bearer` tokens; checks
  `dist/config.js` exists, assigns `window.__CONSOLE_CONFIG__` and leaves `apiToken` empty by
  default; scans `src/**/*.{ts,tsx}` for `dangerouslySetInnerHTML`, `.innerHTML` and
  `document.write`. Result: **0 findings**. API-controlled fields are rendered as React text
  (hostile run-name e2e test), never as HTML; the token is read only at runtime from
  `/config.js` into memory and is never displayed (footer shows only the API base URL).

## 2. Worse than expected

- **No live-backend browser e2e.** Playwright runs against a deterministic mock API harness
  (`e2e/server.mjs`), not the composed FastAPI/PostgreSQL stack; real API contract coverage
  comes from Python API/integration tests + the console compose smoke (readiness, config,
  proxy), so a mock/prod contract drift would only be caught by backend contract tests.
- **Screenshots/GIF were not committed.** States are demonstrated by assertions in
  Playwright/component tests and reproducible locally; there is no checked-in visual artifact.
- **Manual a11y gaps remain.** Automated axe found 0 violations, but there was no manual
  screen-reader session and no 200%/320 px zoom/reflow pass; filter form remount returns focus
  to the first control. These are recorded in `console/A11Y_CHECKLIST.md`.
- **Bundle size is reported, not budgeted.** Production JS is 309.53 kB (93.67 kB gzip); no
  performance budget/regression gate exists (out of M5 scope).
- **CI uses Node 22 while the local run used Node 26.** Both lint/typecheck/Vitest/build/e2e
  pass in CI (`lint-test`), so the support envelope is verified on CI Node 22.

## 3. Decision

- Accept the console gates for M5: lint, `tsc --noEmit`, 45 Vitest tests, 22 Playwright tests
  including 10 axe/keyboard accessibility tests, production build with bundle scan, and the
  static console service included in compose and CI `compose-smoke`.
- Accept the read-only trust boundary: static bundle only talks to the public API via runtime
  config, no DB/queue clients or secrets in the bundle, console container runs unprivileged
  nginx with same-origin `/api/` proxy.
- Record the a11y manual limitations and mock-vs-live e2e caveat for M6/release notes rather
  than treating this report as a live production validation.

## 4. Next

1. M5-T13 closes the milestone with both reports, ADR 008/009 accepted, design 005 Spec vs
   reality, and the console service in compose smoke.
2. M6: audit the console Dockerfile/nginx with the other images (pinned base, non-root, no
   secrets), consider live-backend e2e/smoke expansion and a JS bundle budget, and include
   console availability in SLO/runbook.
3. Optional: capture screenshots/GIF of the runs, run-detail and diff views from the seeded
   harness for release notes.

## 5. Limitations

- Playwright coverage uses mocked API responses in a Node harness; it does not prove
  behaviour against a live backend, slow networks, or production data volumes.
- Accessibility evidence is automated WCAG 2 A/AA + 2.1 A/AA axe scans plus keyboard tests
  and a manual checklist; no assistive-technology (screen reader) session or zoom/reflow pass
  was performed.
- No visual regression snapshots, screenshots or bundle-size budget gate; CSS/JS sizes are a
  point-in-time measurement of this build.
- The console is read-only by design: no run creation, approval decisions, admin/editing or
  chart builder.
- Compose smoke checks HTML/config/asset/proxy and forbidden patterns, not every rendered
  route or browser interaction; full route rendering is covered by Playwright against the mock
  harness.

## 6. Gate checklist

- [x] console shows run status/timeline/diff with robust loading/error/empty states —
      Vitest 45 + Playwright 22 cover runs list, run detail timeline, diff create/detail and
      loading/empty/error/partial/pending/failed states
- [x] Playwright and lint/typecheck/build pass in CI — CI `lint-test` runs lint,
      `tsc --noEmit`, Vitest, build + bundle scan and Chromium Playwright; local run 22 passed
- [x] accessibility basics pass; no secret in bundle — 0 axe violations across routes/states
      and dark scheme, badge label+glyph, keyboard tests, manual checklist; `bundle scan ok`
      and console smoke forbidden-pattern scan clean; token only in runtime `/config.js`
