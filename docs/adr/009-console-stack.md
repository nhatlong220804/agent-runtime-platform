# ADR 009 — React + TypeScript + Vite Console as a Static, Read-Only Client

| Field | Value |
|---|---|
| Status | accepted (implemented M5-T07..T11, T13) |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/005-version-diff-console.md |

## Context

The console provides a simple view of version comparison and a run-status view with an activity
log. It must not become an admin panel, must not talk to the database, and must be deployable
next to the existing compose stack without new runtime services.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Server-rendered Jinja templates from FastAPI | no JS build chain, one process | no typed SPA client surface or component tests | rejected |
| React + TypeScript + Vite SPA, static bundle (chosen) | small; typed API client; static deploy; easy to test with Playwright | adds node toolchain and a static server (nginx) | chosen |
| Next.js / SSR framework | routing, SEO, server components | server runtime to deploy, heavier than an internal read-only console needs | rejected; revisit not expected |
| Desktop app / CLI only | no browser | no browser UI or browser e2e coverage | rejected |
| SPA with privileged API access | simpler auth | browser cannot hold DB/queue/admin credentials; violates trust boundary | rejected |

## Spec vs reality

| Spec said | Reality was | Change made |
|---|---|---|
| React + TypeScript + Vite static bundle, served by nginx as a separate compose service; no secrets, DB or queue clients in the bundle | Implemented (`console/`, Vite 7 / React 19 / TypeScript 5.9): static `dist/`, multi-stage `console/Dockerfile` with unprivileged `nginxinc/nginx-unprivileged:1.27-alpine` (uid 101, port 8080), compose `console` service on `8088:8080`; `scripts/check-bundle.mjs` scans dist+source with 0 findings | Added `/api/` same-origin proxy to `api:8000` so no browser CORS changes are needed; runtime config generated at container start by `40-console-config.sh` |
| Only public REST API; runtime base URL and optional token not baked into the build | Implemented: `/config.js` sets `window.__CONSOLE_CONFIG__` (`apiBaseUrl` default `/api`, `apiToken` empty by default); missing/malformed config renders a config error screen; token stays in memory and is never displayed | None |
| Three views only: runs, run detail, diff selection/result; distinct loading/empty/error/partial states | Implemented: `/runs`, `/runs/:id`, `/diffs`, `/diffs/:id` with URL-synced filters/pagination, seq-ordered timeline, compact tool-call table and per-case explanations; 45 Vitest + 22 Playwright tests cover loading/empty/error/partial/pending/failed states | Run detail also renders error class/trace/UTC timestamps and the diff detail auto-polls pending jobs every 1 s; no admin/editing route added |
| Accessibility: semantics, labels, focus, keyboard, non-colour cues, contrast; axe basics in CI | Implemented: axe WCAG 2 A/AA + 2.1 A/AA scans over primary routes, error/partial/failed and dark scheme = 0 violations; badges have label+glyph; keyboard e2e; manual checklist `console/A11Y_CHECKLIST.md` | Known limitations recorded (no screen-reader manual session, no 200%/320 px zoom pass, filter remount focus); no screenshots/GIF committed |
| No `dangerouslySetInnerHTML` on API-controlled fields; bundle scanned for secret patterns in a test | Implemented: React text rendering (hostile-name e2e), bundle scan in `npm run build` + `check_console` in `scripts/smoke.py` scanning served config/asset; compose smoke includes console readiness, config, asset and proxy checks | Scan lives in the build script and compose smoke rather than only a unit test |

## Decision

- React + TypeScript + Vite, built to static files, served by nginx (or any static server) as a
  separate compose service. The bundle contains no secrets, no database or queue clients.
- The console talks only to the public REST API, with a runtime-configured base URL and an API
  token supplied at runtime (not baked into the build). It is strictly read-only: run list/detail
  with event timeline, diff selection/result and per-case explanation. No admin mutations.
- Three views only in M5: `/runs` (filters, pagination, status badges), `/runs/:id` (status, event
  timeline, error class, linked tool calls from M4), `/diffs` and `/diffs/:id` (provenance,
  summary, regression list, exclusions). Loading, empty, error and partial states are distinct.
- Accessibility: semantic elements, labels, visible focus, keyboard-operable timeline and diff
  navigation, non-colour-only status cues, contrast checked. Playwright e2e plus basic axe checks
  run in CI; `tsc --noEmit`, ESLint and a production build are required gates.
- Rendering escapes all data (React default); no `dangerouslySetInnerHTML` on API-controlled
  fields; bundle is scanned in a test for secret patterns.

## Consequences

- Positive: demonstrates React/TS to a reviewer; static deploy keeps the runtime surface small;
  API-level tests cover behaviour independently of the UI.
- Negative (accepted trade-off): an extra node build step and nginx service in compose; API token
  in browser storage is a simple static-token model, not an identity system.
- Negative: no server-side rendering, which is acceptable for an internal tool.
- Harder later: if editing/admin actions are ever needed, a new trust boundary and CSRF/session
  design are required and must be a separate ADR.

## Revisit trigger

Reopen if the console needs write actions or per-user identity, or if the static-token model is
judged insufficient in the M6 threat review.
