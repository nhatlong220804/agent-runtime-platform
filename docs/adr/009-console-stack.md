# ADR 009 — React + TypeScript + Vite Console as a Static, Read-Only Client

| Field | Value |
|---|---|
| Status | proposed (accepted at M5 start; not implemented) |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/005-version-diff-console.md |

## Context

The JD lists a "simple view in the web console" for the version comparison, a run-status view
with activity log, and React + TypeScript as a stand-out skill. The console must not become an
admin panel, must not talk to the database, and must be deployable next to the existing compose
stack without new runtime services.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Server-rendered Jinja templates from FastAPI | no JS build chain, one process | does not demonstrate React/TS (explicitly listed in JD) | rejected |
| React + TypeScript + Vite SPA, static bundle (chosen) | matches JD; small; typed API client; easy to test with Playwright | adds node toolchain and a static server (nginx) | chosen |
| Next.js / SSR framework | routing, SEO, server components | server runtime to deploy, heavier than an internal read-only console needs | rejected; revisit not expected |
| Desktop app / CLI only | no browser | JD wants web console and browser e2e | rejected |
| SPA with privileged API access | simpler auth | browser cannot hold DB/queue/admin credentials; violates trust boundary | rejected |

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

## Spec vs reality

Not implemented yet. Fill after M5.
