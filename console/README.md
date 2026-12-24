# Agent Platform Console

Read-only React + TypeScript + Vite console for run status and version diffs.
It talks only to the public REST API; the static bundle contains no database or
queue clients and no API tokens.

## Commands

```bash
npm ci
npm run lint
npm run typecheck
npm test
npm run build
npm run e2e
```

`npm run dev` serves the console at `http://127.0.0.1:5173`. `npm run build`
runs `tsc --noEmit`, builds static files to `console/dist/`, copies
`public/config.js` to `dist/config.js` unchanged, and runs
`scripts/check-bundle.mjs` (scans `dist/` for connection strings, credentials,
token literals and hard-coded bearer tokens, checks the default `config.js`
assigns `window.__CONSOLE_CONFIG__` with an empty `apiToken`, and scans
`src/` for `dangerouslySetInnerHTML`/`.innerHTML`/`document.write`).
`npm run check:bundle` runs the scan alone.

`npm test` runs Vitest component/client tests in jsdom (45 tests). `npm run e2e` runs
Playwright (Chromium) against `e2e/server.mjs`, a deterministic harness that
serves `dist/`, a runtime `/config.js` pointing at `/api`, and a seeded mock
REST API (runs list, run detail, events, tool calls, versions, fixture sets,
diffs, diff items; 22 tests including `e2e/accessibility.spec.ts` axe
WCAG A/AA scans and keyboard checks) — no database, Redis or Python server is
required. Install the browser once with `npx playwright install chromium` (CI
uses `--with-deps`). Manual accessibility checklist: [`A11Y_CHECKLIST.md`](A11Y_CHECKLIST.md).

## Runtime configuration

The bundle reads `window.__CONSOLE_CONFIG__` at runtime from `/config.js` (loaded
by `index.html` before the app module):

```js
window.__CONSOLE_CONFIG__ = {
  apiBaseUrl: "http://localhost:8000",
  apiToken: "",
};
```

- Override `dist/config.js` (or serve a generated one) per deployment to point
  at the API and supply the API token at runtime.
- Never bake an API token into the build or commit one in `public/config.js`.
- `apiBaseUrl` may be absolute (`https://api.example.test`) or a relative path
  (`/api`). `apiToken` is optional locally; when non-empty it is sent as
  `Authorization: Bearer <token>` by the typed API client.
- If `/config.js` is missing or malformed, the shell renders a configuration
  error state instead of a blank page.

## Container and compose service (M5-T13)

`console/Dockerfile` is a multi-stage build: a `node:22-alpine` stage runs
`npm ci` and `npm run build` (including the bundle scan), then the static
`dist/` is served by `nginxinc/nginx-unprivileged:1.27-alpine` as uid/gid 101
on port 8080.

- `nginx.conf`: SPA fallback to `index.html`, `/config.js` served with
  `Cache-Control: no-store`, immutable caching for hashed `/assets/`,
  security headers (`X-Content-Type-Options`, `X-Frame-Options`,
  `Referrer-Policy`), `/healthz` returning `ok`, and a same-origin `/api/`
  reverse proxy to `http://api:8000/`.
- `docker-entrypoint.d/40-console-config.sh` generates `/usr/share/nginx/html/config.js`
  at container start from `CONSOLE_API_BASE_URL` (default `/api`) and
  `CONSOLE_API_TOKEN` (default empty), JSON-escaped. No token is baked into
  the image. Set `CONSOLE_API_TOKEN` via compose environment/secret only for
  deployments that require the static-token model.
- Root `docker-compose.yml` runs `console` on host port `8088:8080` after the
  `api` service is healthy. `python scripts/smoke.py` with
  `CONSOLE_BASE_URL=http://localhost:8088` checks the console HTML shell,
  runtime config, built asset, proxied `/api/health/live`, and scans the
  served config + bundle for forbidden secret/URL patterns (CI
  `compose-smoke` does the same).

## Structure

```text
Dockerfile, nginx.conf, docker-entrypoint.d/, .dockerignore
scripts/      check-bundle.mjs (secret/HTML scan used by npm run build)
src/
  api/        typed REST client (types.ts, client.ts), React context
  components/ layout shell, StatusBadge (text + glyph + tone, never colour-only)
  config/     runtime config parser (window.__CONSOLE_CONFIG__)
  fixtures/   story-like run and diff fixtures used by component tests
  lib/        status metadata, UTC formatting, ApiError description, event ordering
  pages/      /runs (filters, pagination, states), /runs/:runId (summary, timeline,
              tool calls), /diffs (versions/fixtures/recent diffs, create form),
              /diffs/:diffId (provenance, summary, regressions/exclusions, items,
              per-case explanation)
  test/       Vitest jsdom setup
e2e/          Playwright specs + deterministic mock API/static server
```

Routes are `/runs`, `/runs/:id`, `/diffs` and `/diffs/:id`; `/` redirects to
`/runs`.

## Runs list (M5-T08)

`/runs` reads filters from the URL (`status`, `agent`, `trigger`, `offset`),
sends them to `GET /runs` as `status`, `agent_name`, `trigger_type`, `limit=20`
and `offset`, and keeps the URL shareable/back-button friendly. The form applies
filters at offset 0 and resets all filters. States are distinct: loading panel,
empty message (`No runs match these filters.`), error alert with the API error
code/message and a Retry button, and stale rows are never shown as current
(previous requests are aborted on filter change). Status badges show a label,
a glyph and a tone; hostile agent names render as text only.

The CSS uses light/dark custom properties and visible `:focus-visible` rings.
Accessibility checks live in `e2e/accessibility.spec.ts` (axe + keyboard) and
the manual record in [`A11Y_CHECKLIST.md`](A11Y_CHECKLIST.md); the static nginx
compose service and the real two-version comparison/reports are delivered in
M5-T12/T13 (see below and root `reports/console_e2e.md`, `reports/version_diff.md`).

## Run detail (M5-T09)

`/runs/:runId` fetches the run, all event pages (`limit=100` with an `after_seq`
cursor loop until `count` is covered) and the sanitised tool-call history
independently. Events are deduplicated and sorted strictly ascending by `seq`
before rendering, so out-of-order responses never reorder the timeline. The
summary shows status, agent/version, trigger, attempt/max, error class (`None`
when absent), error message, trace id and UTC timestamps. The tool-call table
shows step, tool+version, status, policy effect/reason, latency, output bytes
and error code only — raw `result_summary`, `args_summary` and run `output` are
never rendered. Each section has loading, empty and error+Retry states, so a
timeline failure keeps the summary and tool calls visible. `Back to runs` is the
first tab stop; Playwright covers shuffled-timeline ordering, partial retry,
unknown-run error and keyboard navigation.
