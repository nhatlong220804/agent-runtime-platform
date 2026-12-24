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

const AGENT_RUNS = new Map();
let agentRunCounter = 0;

function makeAgentEvents(runId) {
  const stamp = "2026-12-24T08:00:0";
  const base = (seq, type, details = {}) => ({
    id: `${runId}-evt-${seq}`,
    run_id: runId,
    seq,
    type,
    from_status: null,
    to_status: null,
    attempt: 1,
    code: null,
    message: null,
    details,
    created_at: `${stamp}${seq % 10}Z`,
  });
  return [
    base(1, "run.created"),
    base(2, "run.queued"),
    base(3, "run.started"),
    base(4, "agent.model_call", { step: 1, model: "gpt-6.2-sol", message_count: 2, tool_count: 2 }),
    base(5, "agent.model_response", {
      step: 1,
      model: "gpt-6.2-sol",
      has_text: false,
      tool_call_count: 1,
      tool_names: ["search_policy"],
      prompt_tokens: 50,
      completion_tokens: 12,
      text_preview: "",
    }),
    base(6, "tool.requested", {
      step: 1,
      tool_step: 1,
      tool_name: "search_policy",
      arguments_preview: '{"query": "late fee"}',
    }),
    base(7, "tool.result", {
      step: 1,
      tool_step: 1,
      tool_name: "search_policy",
      outcome: "succeeded",
      policy_effect: "allow",
      policy_rule_id: "rule-1",
      latency_ms: 34,
      audit_id: "audit-agent-1",
      preview: '{"items": [{"id": "POL-001", "title": "Late payment fee"}]}',
    }),
    base(8, "agent.model_call", { step: 2, model: "gpt-6.2-sol", message_count: 5, tool_count: 2 }),
    base(9, "agent.model_response", {
      step: 2,
      model: "gpt-6.2-sol",
      has_text: true,
      tool_call_count: 0,
      tool_names: [],
      prompt_tokens: 70,
      completion_tokens: 28,
      text_preview: "A 5% late payment fee applies after the due date.",
    }),
    base(10, "agent.answer", {
      step: 2,
      answer_preview: "A 5% late payment fee applies after the due date.",
      tool_calls: 1,
      prompt_tokens: 120,
      completion_tokens: 40,
    }),
    base(11, "run.succeeded"),
  ];
}

async function readJsonBody(req) {
  let raw = "";
  for await (const chunk of req) {
    raw += chunk;
  }
  try {
    return JSON.parse(raw || "{}");
  } catch {
    return {};
  }
}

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

const DIFF_VERSIONS = [
  {
    id: "ver-base",
    agent_id: "agent-e2e",
    agent_name: "rag-banking-assistant",
    version: "1.0.0",
    model: "fake-model",
    prompt_ref: "sha256:" + "a".repeat(64),
    tools: [{ name: "search_policy", version: "1.0.0" }],
    settings: { temperature: 0 },
    config_hash: "a".repeat(64),
    created_at: "2026-12-24T07:10:00Z",
  },
  {
    id: "ver-candidate",
    agent_id: "agent-e2e",
    agent_name: "rag-banking-assistant",
    version: "2.0.0",
    model: "fake-model",
    prompt_ref: "sha256:" + "b".repeat(64),
    tools: [{ name: "search_policy", version: "1.0.0" }],
    settings: { temperature: 0 },
    config_hash: "b".repeat(64),
    created_at: "2026-12-24T07:10:00Z",
  },
];

const DIFF_FIXTURE_SETS = [
  {
    id: "fs-smoke",
    name: "rag-golden-smoke",
    source: "rag-banking-assistant",
    item_count: 5,
    hash: "c".repeat(64),
    created_at: "2026-12-24T07:10:00Z",
  },
  {
    id: "fs-all",
    name: "rag-golden-all",
    source: "rag-banking-assistant",
    item_count: 150,
    hash: "d".repeat(64),
    created_at: "2026-12-24T07:10:00Z",
  },
];

const DIFF_SUMMARY = {
  n_fixtures: 4,
  compared: 3,
  excluded: 1,
  outcome_changed: 2,
  new_failure: 1,
  fixed_failure: 1,
  latency_regression: 1,
  cost_delta_sum: "0.012500",
  tokens_in_sum: 120,
  tokens_out_sum: 45,
  unknown_cost_n: 0,
  unknown_tokens_n: 0,
  answered_base: 2,
  answered_candidate: 2,
  base_succeeded: 3,
  candidate_succeeded: 3,
  deadline_reached: false,
};

const DIFF_PROVENANCE = {
  config_hashes: { base: "a".repeat(64), candidate: "b".repeat(64) },
  fixture_hash: "c".repeat(64),
  concurrency: 4,
  concurrency_base: 4,
  concurrency_candidate: 4,
  uncontrolled: false,
  latency_threshold: { min_ms: 50, relative_percent: 20 },
  timeout_seconds: 30,
  max_attempts: 3,
  wait_timeout_seconds: 600,
  environment: { runner: "sandbox" },
};

const DIFF_REGRESSIONS = [
  {
    fixture_id: "fix-001",
    flags: ["outcome_changed", "new_failure"],
    explanation_codes: ["outcome_changed", "new_failure"],
  },
  {
    fixture_id: "fix-002",
    flags: ["latency_regression"],
    explanation_codes: ["latency_regression"],
  },
];

const DIFF_FIXED_FAILURES = [
  {
    fixture_id: "fix-003",
    flags: ["outcome_changed", "fixed_failure"],
    explanation_codes: ["outcome_changed", "fixed_failure"],
  },
];

const DIFF_EXCLUSIONS = [
  { fixture_id: "fix-004", side: "candidate", reason: "candidate_timeout" },
];

const DIFF_ITEMS = [
  {
    id: "item-1",
    diff_id: "diff-e2e-detail",
    fixture_id: "fix-001",
    fixture_name: "q-001",
    base_run_id: "run-base-e2e",
    candidate_run_id: "run-cand-e2e",
    outcome_base: "answered",
    outcome_candidate: "failed",
    latency_base_ms: 120,
    latency_candidate_ms: 980,
    cost_base: "0.100000",
    cost_candidate: "0.120000",
    tokens_base: { tokens_in: 80, tokens_out: 20 },
    tokens_candidate: { tokens_in: 100, tokens_out: 25 },
    flags: ["outcome_changed", "new_failure"],
    explanation_codes: ["outcome_changed", "new_failure"],
    excluded_side: null,
    exclusion_reason: null,
  },
  {
    id: "item-2",
    diff_id: "diff-e2e-detail",
    fixture_id: "fix-002",
    fixture_name: "q-002",
    base_run_id: "run-base-e2e-2",
    candidate_run_id: "run-cand-e2e-2",
    outcome_base: "answered",
    outcome_candidate: "answered",
    latency_base_ms: 100,
    latency_candidate_ms: 400,
    cost_base: "0.050000",
    cost_candidate: "0.050000",
    tokens_base: { tokens_in: 50, tokens_out: 10 },
    tokens_candidate: { tokens_in: 50, tokens_out: 10 },
    flags: ["latency_regression"],
    explanation_codes: ["latency_regression"],
    excluded_side: null,
    exclusion_reason: null,
  },
  {
    id: "item-3",
    diff_id: "diff-e2e-detail",
    fixture_id: "fix-003",
    fixture_name: "q-003",
    base_run_id: "run-base-e2e-3",
    candidate_run_id: "run-cand-e2e-3",
    outcome_base: "failed",
    outcome_candidate: "answered",
    latency_base_ms: null,
    latency_candidate_ms: 110,
    cost_base: null,
    cost_candidate: "0.030000",
    tokens_base: null,
    tokens_candidate: { tokens_in: 40, tokens_out: 12 },
    flags: ["outcome_changed", "fixed_failure"],
    explanation_codes: ["outcome_changed", "fixed_failure"],
    excluded_side: null,
    exclusion_reason: null,
  },
];

function makeDiffJob(id, status) {
  const succeeded = status === "succeeded";
  return {
    id,
    base_version_id: "ver-base",
    candidate_version_id: "ver-candidate",
    fixture_set_id: "fs-smoke",
    status,
    settings: { concurrency: 4 },
    summary: succeeded ? DIFF_SUMMARY : null,
    provenance: succeeded ? DIFF_PROVENANCE : null,
    exclusions: succeeded ? DIFF_EXCLUSIONS : [],
    regressions: succeeded ? DIFF_REGRESSIONS : [],
    fixed_failures: succeeded ? DIFF_FIXED_FAILURES : [],
    error_code: status === "failed" ? "base_run_failures" : null,
    created_at: "2026-12-24T07:10:00Z",
    started_at: status === "queued" ? null : "2026-12-24T07:10:01Z",
    finished_at: succeeded || status === "failed" ? "2026-12-24T07:10:09Z" : null,
  };
}

const DIFF_JOB_IDS = new Set(["diff-e2e-detail", "diff-e2e-failed", "diff-e2e-new"]);

async function handleApi(req, res, url) {
  if (url.pathname === "/api/runs" && req.method === "POST") {
    const body = await readJsonBody(req);
    const idempotencyKey = req.headers["idempotency-key"] ?? "";
    if (!idempotencyKey) {
      sendJson(res, 400, {
        error: { code: "invalid_request", message: "Idempotency-Key header is required" },
      });
      return;
    }
    const input = body.input ?? {};
    if (typeof input.prompt !== "string" || input.prompt.trim() === "") {
      sendJson(res, 422, {
        error: { code: "invalid_request", message: "input.prompt must not be blank" },
      });
      return;
    }
    agentRunCounter += 1;
    const runId = `agent-e2e-${String(agentRunCounter).padStart(3, "0")}`;
    const stamp = new Date(Date.UTC(2026, 11, 24, 8, 0, 0)).toISOString();
    const run = {
      ...makeRun(0),
      id: runId,
      agent_name: typeof body.agent_name === "string" ? body.agent_name : "agent-demo",
      agent_version: typeof body.agent_version === "string" ? body.agent_version : "m7",
      trigger_type: "api",
      input,
      status: "succeeded",
      attempt: 1,
      started_at: stamp,
      finished_at: stamp,
      output: {
        answer:
          "A 5% late payment fee applies after the due date, capped at 500,000 VND, with a 3 day grace period. Accounts ACC-1002 and ACC-1004 are more than 30 days past due.",
        model: "gpt-6.2-sol",
        steps: 2,
        tool_calls: 1,
        usage: { prompt_tokens: 120, completion_tokens: 40 },
      },
      error_code: null,
      error_message: null,
      created_at: stamp,
      updated_at: stamp,
    };
    AGENT_RUNS.set(runId, { run, events: makeAgentEvents(runId) });
    sendJson(res, 201, { ...run, status: "queued" });
    return;
  }
  if (url.pathname === "/api/diffs" && req.method === "POST") {
    req.resume();
    sendJson(res, 202, { diff_id: "diff-e2e-new", status: "queued" });
    return;
  }
  if (req.method !== "GET") {
    sendJson(res, 404, { error: { code: "not_found", message: "Unknown mock endpoint." } });
    return;
  }

  const agentStreamMatch = url.pathname.match(/^\/api\/runs\/([^/]+)\/events\/stream$/);
  if (agentStreamMatch) {
    const runId = decodeURIComponent(agentStreamMatch[1]);
    const stored = AGENT_RUNS.get(runId);
    if (!stored) {
      sendJson(res, 404, { error: { code: "run_not_found", message: `run ${runId} not found` } });
      return;
    }
    const payload = stored.events
      .map((event) => `id: ${event.seq}\ndata: ${JSON.stringify(event)}\n\n`)
      .join("");
    res.writeHead(200, {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "no-store",
    });
    res.end(payload);
    return;
  }

  const agentRunMatch = url.pathname.match(/^\/api\/runs\/([^/]+)(\/events|\/tool-calls)?$/);
  if (agentRunMatch && AGENT_RUNS.has(decodeURIComponent(agentRunMatch[1]))) {
    const runId = decodeURIComponent(agentRunMatch[1]);
    const stored = AGENT_RUNS.get(runId);
    const suffix = agentRunMatch[2] ?? "";
    if (suffix === "") {
      sendJson(res, 200, stored.run);
      return;
    }
    if (suffix === "/events") {
      const afterSeq = Number(url.searchParams.get("after_seq") ?? "0");
      const items = stored.events.filter((event) => event.seq > (Number.isFinite(afterSeq) ? afterSeq : 0));
      sendJson(res, 200, { items, limit: 500, offset: 0, count: items.length });
      return;
    }
    sendJson(res, 200, {
      run_id: runId,
      items: [
        {
          ...DETAIL_TOOL_CALLS[0],
          id: `${runId}-tc-1`,
          run_id: runId,
          policy_effect: "allow",
          result_summary: { status: "succeeded" },
        },
      ],
      count: 1,
    });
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

  const versionsMatch = url.pathname.match(/^\/api\/agents\/([^/]+)\/versions$/);
  if (versionsMatch) {
    const agentName = decodeURIComponent(versionsMatch[1]);
    if (agentName !== "rag-banking-assistant") {
      sendJson(res, 404, {
        error: { code: "agent_not_found", message: `no versions for ${agentName}` },
      });
      return;
    }
    sendJson(res, 200, { items: DIFF_VERSIONS, count: DIFF_VERSIONS.length });
    return;
  }

  if (url.pathname === "/api/fixture-sets") {
    sendJson(res, 200, { items: DIFF_FIXTURE_SETS, count: DIFF_FIXTURE_SETS.length });
    return;
  }

  if (url.pathname === "/api/diffs") {
    sendJson(res, 200, {
      items: [makeDiffJob("diff-e2e-detail", "succeeded"), makeDiffJob("diff-e2e-failed", "failed")],
      count: 2,
    });
    return;
  }

  const diffItemsMatch = url.pathname.match(/^\/api\/diffs\/([^/]+)\/items$/);
  if (diffItemsMatch) {
    const diffId = decodeURIComponent(diffItemsMatch[1]);
    if (!DIFF_JOB_IDS.has(diffId)) {
      sendJson(res, 404, { error: { code: "diff_not_found", message: `diff ${diffId} not found` } });
      return;
    }
    const status = diffId === "diff-e2e-failed" ? "failed" : "succeeded";
    if (status !== "succeeded") {
      sendJson(res, 200, { items: [], limit: 20, offset: 0, count: 0 });
      return;
    }
    const flag = url.searchParams.get("flag");
    const limitRaw = Number(url.searchParams.get("limit") ?? "20");
    const offsetRaw = Number(url.searchParams.get("offset") ?? "0");
    const limit = Number.isFinite(limitRaw) ? Math.min(Math.max(limitRaw, 1), 100) : 20;
    const offset = Number.isFinite(offsetRaw) && offsetRaw >= 0 ? offsetRaw : 0;
    const allItems = DIFF_ITEMS.map((item) => ({ ...item, diff_id: diffId }));
    const filtered = flag === null ? allItems : allItems.filter((item) => item.flags.includes(flag));
    sendJson(res, 200, {
      items: filtered.slice(offset, offset + limit),
      limit,
      offset,
      count: filtered.length,
    });
    return;
  }

  const diffItemMatch = url.pathname.match(/^\/api\/diffs\/([^/]+)\/items\/([^/]+)$/);
  if (diffItemMatch) {
    const diffId = decodeURIComponent(diffItemMatch[1]);
    const fixtureRef = decodeURIComponent(diffItemMatch[2]);
    if (!DIFF_JOB_IDS.has(diffId)) {
      sendJson(res, 404, { error: { code: "diff_not_found", message: `diff ${diffId} not found` } });
      return;
    }
    const found = DIFF_ITEMS.find(
      (item) => item.fixture_id === fixtureRef || item.fixture_name === fixtureRef
    );
    if (!found) {
      sendJson(res, 404, {
        error: { code: "diff_item_not_found", message: `item ${fixtureRef} not found` },
      });
      return;
    }
    sendJson(res, 200, { ...found, diff_id: diffId });
    return;
  }

  const diffMatch = url.pathname.match(/^\/api\/diffs\/([^/]+)$/);
  if (diffMatch) {
    const diffId = decodeURIComponent(diffMatch[1]);
    if (!DIFF_JOB_IDS.has(diffId)) {
      sendJson(res, 404, { error: { code: "diff_not_found", message: `diff ${diffId} not found` } });
      return;
    }
    if (diffId === "diff-e2e-new") {
      const cookie = req.headers.cookie ?? "";
      if (!cookie.includes("e2e_diff_poll=seen")) {
        sendJson(res, 200, makeDiffJob(diffId, "queued"), {
          "Set-Cookie": "e2e_diff_poll=seen; Path=/; SameSite=Lax",
        });
        return;
      }
      sendJson(res, 200, makeDiffJob(diffId, "succeeded"));
      return;
    }
    sendJson(
      res,
      200,
      makeDiffJob(diffId, diffId === "diff-e2e-failed" ? "failed" : "succeeded")
    );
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
