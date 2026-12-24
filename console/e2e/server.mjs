/*
 * Deterministic e2e harness: serves the built console from dist/, a runtime
 * config pointing at the same-origin /api prefix, and a small mock REST API
 * seeded with story-like runs. No database, Redis or Python server required.
 * All state is per-request or cookie-scoped so tests are independent.
 */
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { extname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(fileURLToPath(new URL("..", import.meta.url)));
const distDir = join(root, "dist");
const host = "127.0.0.1";
const port = Number(process.env.E2E_PORT ?? 4173);

const STATUSES = ["succeeded", "failed", "queued", "running", "timed_out", "cancelled", "blocked"];
const TRIGGERS = ["api", "chat", "cron", "webhook", "diff"];
const AGENTS = ["rag-banking-assistant", "echo"];
const HOSTILE_AGENT = '<img src=x onerror="window.__xss=1">';

function makeRun(index) {
  const stamp = new Date(Date.UTC(2026, 11, 24, 7, 0, 0) - index * 60_000);
  const iso = stamp.toISOString();
  return {
    id: `e2e-${String(index).padStart(3, "0")}`,
    agent_name: index === 0 ? HOSTILE_AGENT : AGENTS[index % 2],
    agent_version: index % 2 === 0 ? "1.2.0" : "0.1.0",
    agent_version_id: null,
    trigger_type: TRIGGERS[index % TRIGGERS.length],
    trigger_key: null,
    schedule_id: null,
    trace_id: null,
    input: { message: `fixture message ${index}` },
    status: STATUSES[index % STATUSES.length],
    attempt: index % 2 === 0 ? 1 : 0,
    max_attempts: 3,
    timeout_seconds: 30,
    available_at: iso,
    cancel_requested: false,
    started_at: null,
    finished_at: null,
    heartbeat_at: null,
    deadline_at: null,
    row_version: 1,
    output: null,
    error_code: null,
    error_message: null,
    created_at: iso,
    updated_at: iso,
  };
}

const RUNS = Array.from({ length: 25 }, (_, index) => makeRun(index));

const DETAIL_RUN_IDS = new Set(["e2e-run-detail", "e2e-run-partial"]);

function detailRun(runId) {
  return {
    ...makeRun(0),
    id: runId,
    agent_name: "rag-banking-assistant",
    agent_version: "1.2.0",
    trigger_type: "api",
    status: "succeeded",
    attempt: 1,
    started_at: "2026-12-24T07:00:02Z",
    finished_at: "2026-12-24T07:00:04Z",
    trace_id: "trace-e2e-1",
    output: { answer: "RAW_RUN_OUTPUT_NOT_SHOWN" },
    error_code: null,
    error_message: null,
    created_at: "2026-12-24T07:00:00Z",
    updated_at: "2026-12-24T07:00:04Z",
  };
}

const DETAIL_EVENTS = [
  {
    id: "evt-1",
    run_id: "e2e-run-detail",
    seq: 1,
    type: "run.created",
    from_status: null,
    to_status: "queued",
    attempt: null,
    code: null,
    message: null,
    details: {},
    created_at: "2026-12-24T07:00:00Z",
  },
  {
    id: "evt-2",
    run_id: "e2e-run-detail",
    seq: 2,
    type: "run.queued",
    from_status: null,
    to_status: "queued",
    attempt: null,
    code: null,
    message: null,
    details: {},
    created_at: "2026-12-24T07:00:01Z",
  },
  {
    id: "evt-3",
    run_id: "e2e-run-detail",
    seq: 3,
    type: "run.started",
    from_status: "queued",
    to_status: "running",
    attempt: 1,
    code: null,
    message: null,
    details: {},
    created_at: "2026-12-24T07:00:02Z",
  },
  {
    id: "evt-4",
    run_id: "e2e-run-detail",
    seq: 4,
    type: "run.succeeded",
    from_status: "running",
    to_status: "succeeded",
    attempt: 1,
    code: null,
    message: null,
    details: {},
    created_at: "2026-12-24T07:00:04Z",
  },
];

const DETAIL_TOOL_CALLS = [
  {
    id: "tc-1",
    run_id: "e2e-run-detail",
    attempt_token: "attempt-token-1",
    step: 1,
    tool_name: "search_policy",
    tool_version: "1.0.0",
    args_hash: "hash-1",
    args_summary: { query: "savings rate" },
    status: "succeeded",
    policy_rule_id: "rule-1",
    policy_rule_version: 2,
    policy_effect: "allow",
    reason_code: null,
    started_at: "2026-12-24T07:00:02Z",
    finished_at: "2026-12-24T07:00:02.120Z",
    latency_ms: 120,
    output_bytes: 640,
    result_summary: {
      status: "succeeded",
      raw_output: "RAW_TOOL_OUTPUT_SHOULD_NOT_RENDER",
    },
    error_code: null,
    audit_id: "audit-1",
    approval_id: null,
  },
  {
    id: "tc-2",
    run_id: "e2e-run-detail",
    attempt_token: "attempt-token-1",
    step: 2,
    tool_name: "query_sql",
    tool_version: "1.0.0",
    args_hash: "hash-2",
    args_summary: { sql: "select 1" },
    status: "awaiting_approval",
    policy_rule_id: "rule-2",
    policy_rule_version: 1,
    policy_effect: "require_approval",
    reason_code: "approval_required",
    started_at: null,
    finished_at: null,
    latency_ms: null,
    output_bytes: null,
    result_summary: null,
    error_code: "approval_required",
    audit_id: "audit-2",
    approval_id: "approval-1",
  },
];

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
};

function sendJson(res, status, body, extraHeaders = {}) {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(payload),
    "Cache-Control": "no-store",
    ...extraHeaders,
  });
  res.end(payload);
}

function filterRuns(url) {
  const status = url.searchParams.get("status");
  const agentName = url.searchParams.get("agent_name");
  const triggerType = url.searchParams.get("trigger_type");
  const limitRaw = Number(url.searchParams.get("limit") ?? "20");
  const offsetRaw = Number(url.searchParams.get("offset") ?? "0");
  const limit = Number.isFinite(limitRaw) ? Math.min(Math.max(limitRaw, 1), 100) : 20;
  const offset = Number.isFinite(offsetRaw) && offsetRaw >= 0 ? offsetRaw : 0;
  const filtered = RUNS.filter(
    (run) =>
      (status === null || run.status === status) &&
      (agentName === null || run.agent_name === agentName) &&
      (triggerType === null || run.trigger_type === triggerType)
  );
  return {
    items: filtered.slice(offset, offset + limit),
    limit,
    offset,
    count: filtered.length,
  };
}

async function handleApi(req, res, url) {
  if (req.method !== "GET") {
    sendJson(res, 404, { error: { code: "not_found", message: "Unknown mock endpoint." } });
    return;
  }
  if (url.pathname === "/api/runs") {
    const agentName = url.searchParams.get("agent_name");
    if (agentName === "api-down") {
      sendJson(res, 503, {
        error: { code: "api_unavailable", message: "API is temporarily unavailable." },
      });
      return;
    }
    if (agentName === "empty-agent") {
      sendJson(res, 200, { items: [], limit: 20, offset: 0, count: 0 });
      return;
    }
    if (agentName === "api-flaky") {
      const cookie = req.headers.cookie ?? "";
      if (!cookie.includes("e2e_flaky=seen")) {
        sendJson(
          res,
          503,
          { error: { code: "api_unavailable", message: "API is temporarily unavailable." } },
          { "Set-Cookie": "e2e_flaky=seen; Path=/; SameSite=Lax" }
        );
        return;
      }
      sendJson(res, 200, filterRuns(new URL("http://127.0.0.1/api/runs")));
      return;
    }
    sendJson(res, 200, filterRuns(url));
    return;
  }

  const detailMatch = url.pathname.match(/^\/api\/runs\/([^/]+)(\/events|\/tool-calls)?$/);
  if (detailMatch) {
    const runId = decodeURIComponent(detailMatch[1]);
    const suffix = detailMatch[2] ?? "";
    if (!DETAIL_RUN_IDS.has(runId)) {
      sendJson(res, 404, {
        error: { code: "run_not_found", message: `run ${runId} not found` },
      });
      return;
    }
    if (suffix === "") {
      sendJson(res, 200, detailRun(runId));
      return;
    }
    if (suffix === "/tool-calls") {
      sendJson(res, 200, {
        run_id: runId,
        items: DETAIL_TOOL_CALLS.map((call) => ({ ...call, run_id: runId })),
        count: DETAIL_TOOL_CALLS.length,
      });
      return;
    }
    if (runId === "e2e-run-partial") {
      const cookie = req.headers.cookie ?? "";
      if (!cookie.includes("e2e_detail_flaky=seen")) {
        sendJson(
          res,
          503,
          { error: { code: "internal_error", message: "events temporarily unavailable" } },
          { "Set-Cookie": "e2e_detail_flaky=seen; Path=/; SameSite=Lax" }
        );
        return;
      }
      sendJson(res, 200, {
        items: DETAIL_EVENTS.slice(0, 2),
        limit: 100,
        offset: 0,
        count: 2,
      });
      return;
    }
    // Deliberately shuffled: the console must render strictly by seq.
    sendJson(res, 200, {
      items: [DETAIL_EVENTS[3], DETAIL_EVENTS[0], DETAIL_EVENTS[2], DETAIL_EVENTS[1]],
      limit: 100,
      offset: 0,
      count: DETAIL_EVENTS.length,
    });
    return;
  }

  sendJson(res, 404, { error: { code: "not_found", message: "Unknown mock endpoint." } });
}

async function serveStatic(res, pathname) {
  const relative = pathname === "/" ? "/index.html" : pathname;
  let filePath = resolve(join(distDir, `.${relative}`));
  if (!filePath.startsWith(distDir)) {
    res.writeHead(403);
    res.end("Forbidden");
    return;
  }
  try {
    const info = await stat(filePath);
    if (info.isDirectory()) {
      filePath = join(filePath, "index.html");
    }
  } catch {
    // SPA fallback for client-side routes without a file extension.
    if (extname(relative) !== "") {
      res.writeHead(404);
      res.end("Not found");
      return;
    }
    filePath = join(distDir, "index.html");
  }
  try {
    const data = await readFile(filePath);
    res.writeHead(200, {
      "Content-Type": MIME[extname(filePath)] ?? "application/octet-stream",
      "Content-Length": data.length,
      "Cache-Control": "no-store",
    });
    res.end(data);
  } catch {
    res.writeHead(404);
    res.end("Not found");
  }
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", `http://${host}:${port}`);
  try {
    if (url.pathname === "/config.js") {
      const body =
        'window.__CONSOLE_CONFIG__ = { apiBaseUrl: "/api", apiToken: "" };\n';
      res.writeHead(200, {
        "Content-Type": "text/javascript; charset=utf-8",
        "Cache-Control": "no-store",
      });
      res.end(body);
      return;
    }
    if (url.pathname.startsWith("/api/")) {
      await handleApi(req, res, url);
      return;
    }
    await serveStatic(res, url.pathname);
  } catch (error) {
    res.writeHead(500, { "Content-Type": "text/plain; charset=utf-8" });
    res.end(`e2e harness error: ${String(error)}`);
  }
});

server.listen(port, host, () => {
  console.log(`e2e harness listening on http://${host}:${port}`);
});
