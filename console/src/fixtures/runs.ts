import type { RunOut } from "../api/types";

const BASE_RUN: RunOut = {
  id: "00000000-0000-0000-0000-000000000001",
  agent_name: "rag-banking",
  agent_version: "1.2.0",
  agent_version_id: null,
  trigger_type: "api",
  trigger_key: null,
  schedule_id: null,
  trace_id: null,
  input: { message: "What is the savings rate?" },
  status: "queued",
  attempt: 0,
  max_attempts: 3,
  timeout_seconds: 30,
  available_at: "2026-12-24T07:00:00Z",
  cancel_requested: false,
  started_at: null,
  finished_at: null,
  heartbeat_at: null,
  deadline_at: null,
  row_version: 1,
  output: null,
  error_code: null,
  error_message: null,
  created_at: "2026-12-24T07:00:00Z",
  updated_at: "2026-12-24T07:00:00Z",
};

export function makeRun(overrides: Partial<RunOut> = {}): RunOut {
  return { ...BASE_RUN, ...overrides };
}

/** Story-like fixtures covering every run status and trigger type. */
export const sampleRuns: RunOut[] = [
  makeRun({
    id: "run-succeeded",
    agent_name: "rag-banking",
    agent_version: "1.2.0",
    trigger_type: "api",
    status: "succeeded",
    attempt: 1,
    started_at: "2026-12-24T07:00:02Z",
    finished_at: "2026-12-24T07:00:04Z",
    created_at: "2026-12-24T07:00:00Z",
    updated_at: "2026-12-24T07:00:04Z",
    output: { answer: "The savings rate is 4.25%." },
  }),
  makeRun({
    id: "run-failed",
    agent_name: "rag-banking",
    agent_version: "1.1.0",
    trigger_type: "chat",
    status: "failed",
    attempt: 3,
    error_code: "agent_error",
    error_message: "Model rejected the request.",
    created_at: "2026-12-24T06:58:00Z",
    updated_at: "2026-12-24T06:58:09Z",
  }),
  makeRun({
    id: "run-timed-out",
    agent_name: "echo",
    agent_version: "0.1.0",
    trigger_type: "diff",
    status: "timed_out",
    attempt: 1,
    error_code: "run_timed_out",
    error_message: "Run exceeded its timeout.",
    created_at: "2026-12-24T06:56:00Z",
    updated_at: "2026-12-24T06:56:30Z",
  }),
  makeRun({
    id: "run-running",
    agent_name: "echo",
    agent_version: "0.1.0",
    trigger_type: "cron",
    trigger_key: "cron|schedule-1|slot-1",
    status: "running",
    attempt: 1,
    created_at: "2026-12-24T06:54:00Z",
    updated_at: "2026-12-24T06:54:05Z",
  }),
  makeRun({
    id: "run-blocked",
    agent_name: "rag-banking",
    agent_version: "1.2.0",
    trigger_type: "webhook",
    trigger_key: "webhook|delivery-1",
    status: "blocked",
    attempt: 1,
    created_at: "2026-12-24T06:52:00Z",
    updated_at: "2026-12-24T06:52:03Z",
  }),
  makeRun({
    id: "run-cancelled",
    agent_name: "echo",
    agent_version: "0.1.0",
    trigger_type: "api",
    status: "cancelled",
    attempt: 0,
    cancel_requested: true,
    created_at: "2026-12-24T06:50:00Z",
    updated_at: "2026-12-24T06:50:01Z",
  }),
  makeRun({
    id: "run-queued",
    agent_name: "rag-banking",
    agent_version: "1.2.0",
    trigger_type: "api",
    status: "queued",
    attempt: 0,
    created_at: "2026-12-24T06:48:00Z",
    updated_at: "2026-12-24T06:48:00Z",
  }),
];

export function makeRunList(
  items: RunOut[],
  overrides: Partial<{ limit: number; offset: number; count: number }> = {}
) {
  return {
    items,
    limit: overrides.limit ?? 20,
    offset: overrides.offset ?? 0,
    count: overrides.count ?? items.length,
  };
}
