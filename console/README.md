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
```

`npm run dev` serves the console at `http://127.0.0.1:5173`. `npm run build`
emits static files to `console/dist/` and copies `public/config.js` to
`dist/config.js` unchanged.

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

## Structure

```text
src/
  api/        typed REST client (types.ts, client.ts), React context
  components/ layout shell (header nav, main outlet, footer API base)
  config/     runtime config parser (window.__CONSOLE_CONFIG__)
  pages/      route placeholders for /runs, /runs/:id, /diffs, /diffs/:id
```

Routes are `/runs`, `/runs/:id`, `/diffs` and `/diffs/:id`; `/` redirects to
`/runs`. Later M5 tasks fill the run list/detail and diff views, add Playwright
e2e/a11y checks and the static nginx compose service.
