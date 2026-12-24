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
  if (url.pathname !== "/api/runs" || req.method !== "GET") {
    sendJson(res, 404, { error: { code: "not_found", message: "Unknown mock endpoint." } });
    return;
  }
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
