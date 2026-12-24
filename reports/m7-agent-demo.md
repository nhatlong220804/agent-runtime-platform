# M7 Transparent LLM Agent Demo - Evidence

> Supporting report, not a production readiness claim. M7 is a **demo layer** on top of the
> v0.1.0 runtime platform. Live artifacts (screenshots, raw JSON) are in the git-ignored
> `reports/local/live_demo/m7/` folder; this report records what was measured.

## Measured

| Item | Result | Evidence |
|---|---|---|
| Demo tool server | `agent-platform-demo-tools` v1.1.0 registered over real MCP stdio, health `connected`, tools `search_policy` + `query_sql` discovered with schema hashes, allow policy rules created/kept | `docker compose exec worker python scripts/seed_agent_demo.py` (2 rules created; re-run keeps them) |
| Live model provider | `https://api-a6api.asia/v1`, model `gpt-6.2-sol`, OpenAI-compatible native tool calling; key supplied only via worker env `MODEL_PROVIDER_API_KEY` | worker env check `url_set=True key_set=True model=gpt-6.2-sol runner=auto` |
| API run sample | run `33bd1fc2-e37c-405e-aefb-6b7d4606d7be` succeeded, 2 model steps, 2 tool calls (`search_policy`, `query_sql`) both succeeded, policy `allow`, 2 audit rows, usage 1360 in / 260 out tokens | `reports/local/live_demo/m7/api_run.json` |
| UI run sample (headed Playwright) | run `1d72fdd8-a4ee-4209-a384-f81f83ffc8e5` submitted from `/agent`, succeeded, 13 trace events (3 lifecycle + 8 agent/tool + `run.succeeded`), 2 tool calls, 2 audit rows, usage 1380 in / 288 out, final answer cites POL-001 + ACC-1002/ACC-1004 | `reports/local/live_demo/m7/ui_run.json`, screenshots `01_agent_empty.png` .. `04_run_detail_tool_calls.png` |
| Trace shape | `run.created -> run.queued -> run.started -> agent.model_call -> agent.model_response -> tool.requested -> tool.result -> tool.requested -> tool.result -> agent.model_call -> agent.model_response -> agent.answer -> run.succeeded` | `ui_run.json`, screenshot `03_agent_answer_trace.png` |
| Console tests | 49 Vitest passed (incl. 4 AgentPage), 25 Playwright passed (incl. 3 agent + axe), ESLint/tsc/build/bundle-scan green | local commands 2026-12-25 |
| Python tests | 670 non-integration (665 passed, 5 Windows skips), 87 integration (Postgres+Redis) passed, ruff clean | local commands 2026-12-25 |

Live answer (untrusted model text, rendered as text):

> The late payment fee is 5% of the outstanding minimum payment, capped at 500,000 VND per
> statement cycle. A 3-calendar-day grace period applies before the fee is charged.
> Accounts more than 30 days past due: ACC-1002 - Tran Binh (42 days), ACC-1004 - Pham Dung
> (61 days). Used `search_policy` and `query_sql`.

## Problems found and fixed during the live demo

1. **Demo tool schema lacked table hints.** First live run guessed a `ledger` table and hit two
   `tool_error` results before recovering with `SELECT * FROM accounts`-style query. Fixed by
   giving `query_sql`/`search_policy` parameter descriptions (table/column names) in the MCP
   tool schema, allowing one trailing semicolon, and bumping the demo server version to 1.1.0.
   Re-seeded: next live run made 2 tool calls, both succeeded on first attempt.
2. **Console history fetch used `limit=500`** while `API_MAX_PAGE_SIZE=100`; the SSE trace
   rendered, but the terminal history merge received HTTP 422 so the final answer block never
   appeared. Fixed with paginated `loadAllEvents` (100 per page via `after_seq`) and a Vitest
   handler that rejects `limit > 100`; rebuilt console and re-ran the headed Playwright demo.

## Worse / limits

- Not production-ready, same accepted risks as v0.1.0 (no API auth/multi-tenancy, single host).
- No token streaming, no persistent multi-turn threads, no LLM tool-approval resume.
- Model-call usage is recorded in output/events but not enforced as a hard cost budget in this
  loop; bounded by `max_steps` 1..8, tool rate limits and provider timeout.
- Live run latency: each MCP tool call spawns a short-lived stdio server (~1.1-1.4 s per call);
  model calls took several seconds each. Demo-scale only.

## Decision

M7 acceptance gate met for a demo layer; keep `RUNNER=auto` so existing echo/sandbox flows
stay unchanged and prompt inputs route to the LLM runner. Rotate the user-supplied provider
API key after the demo.

## Next

Optional follow-ups: token streaming, multi-turn thread state, approval buttons wired to the
existing approval/resume API for LLM runs, and budget pre-checks via the existing ModelGateway
pricing/budget tables.
