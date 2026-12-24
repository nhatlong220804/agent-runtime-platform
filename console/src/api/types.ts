export interface ApiErrorEnvelope {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
  };
}

export interface RunOut {
  id: string;
  agent_name: string;
  agent_version: string;
  agent_version_id: string | null;
  trigger_type: string;
  trigger_key: string | null;
  schedule_id: string | null;
  trace_id: string | null;
  input: Record<string, unknown>;
  status: string;
  attempt: number;
  max_attempts: number;
  timeout_seconds: number;
  available_at: string;
  cancel_requested: boolean;
  started_at: string | null;
  finished_at: string | null;
  heartbeat_at: string | null;
  deadline_at: string | null;
  row_version: number;
  output: Record<string, unknown> | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface RunListOut {
  items: RunOut[];
  limit: number;
  offset: number;
  count: number;
}

export interface RunEventOut {
  id: string;
  run_id: string;
  seq: number;
  type: string;
  from_status: string | null;
  to_status: string | null;
  attempt: number | null;
  code: string | null;
  message: string | null;
  details: Record<string, unknown>;
  created_at: string | null;
}

export interface RunEventListOut {
  items: RunEventOut[];
  limit: number;
  offset: number;
  count: number;
  after_seq?: number | null;
}

export interface ToolCallHistoryOut {
  id: string;
  run_id: string;
  attempt_token: string;
  step: number;
  tool_name: string;
  tool_version: string;
  args_hash: string;
  args_summary: Record<string, unknown>;
  status: string;
  policy_rule_id: string | null;
  policy_rule_version: number | null;
  policy_effect: string | null;
  reason_code: string | null;
  started_at: string | null;
  finished_at: string | null;
  latency_ms: number | null;
  output_bytes: number | null;
  result_summary: Record<string, unknown> | null;
  error_code: string | null;
  audit_id: string | null;
  approval_id: string | null;
}

export interface ToolCallHistoryListOut {
  run_id: string;
  items: ToolCallHistoryOut[];
  count: number;
}

export interface AgentVersionOut {
  id: string;
  agent_id: string;
  agent_name: string;
  version: string;
  model: string;
  prompt_ref: string;
  tools: Array<Record<string, string>>;
  settings: Record<string, unknown>;
  config_hash: string;
  created_at: string;
}

export interface AgentVersionListOut {
  items: AgentVersionOut[];
  count: number;
}

export interface FixtureSetOut {
  id: string;
  name: string;
  source: string;
  item_count: number;
  hash: string;
  created_at: string;
}

export interface FixtureOut {
  id: string;
  set_id: string;
  name: string;
  payload: Record<string, unknown>;
  payload_hash: string;
}

export interface FixtureSetDetailOut extends FixtureSetOut {
  items: FixtureOut[];
  limit: number;
  offset: number;
  count: number;
}

export interface FixtureSetListOut {
  items: FixtureSetOut[];
  count: number;
}

export interface DiffCreateRequest {
  base_version_id: string;
  candidate_version_id: string;
  fixture_set_id: string;
  settings?: Record<string, unknown>;
}

export interface DiffCreateOut {
  diff_id: string;
  status: string;
}

export interface DiffExclusionOut {
  fixture_id: string;
  side: string;
  reason: string;
}

export interface DiffFlaggedItemOut {
  fixture_id: string;
  flags: string[];
  explanation_codes: string[];
}

export interface DiffItemOut {
  id: string;
  diff_id: string;
  fixture_id: string;
  fixture_name: string | null;
  base_run_id: string | null;
  candidate_run_id: string | null;
  outcome_base: string | null;
  outcome_candidate: string | null;
  latency_base_ms: number | null;
  latency_candidate_ms: number | null;
  cost_base: string | null;
  cost_candidate: string | null;
  tokens_base: { tokens_in?: number; tokens_out?: number } | null;
  tokens_candidate: { tokens_in?: number; tokens_out?: number } | null;
  flags: string[];
  explanation_codes: string[];
  excluded_side: string | null;
  exclusion_reason: string | null;
}

export interface DiffItemListOut {
  items: DiffItemOut[];
  limit: number;
  offset: number;
  count: number;
}

export interface DiffJobOut {
  id: string;
  base_version_id: string;
  candidate_version_id: string;
  fixture_set_id: string;
  status: string;
  settings: Record<string, unknown>;
  summary: Record<string, unknown> | null;
  provenance: Record<string, unknown> | null;
  exclusions: DiffExclusionOut[];
  regressions: DiffFlaggedItemOut[];
  fixed_failures: DiffFlaggedItemOut[];
  error_code: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface DiffJobListOut {
  items: DiffJobOut[];
  count: number;
}
