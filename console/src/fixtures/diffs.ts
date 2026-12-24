import type {
  AgentVersionOut,
  DiffItemOut,
  DiffJobOut,
  FixtureSetOut,
} from "../api/types";

const CREATED = "2026-12-24T07:10:00Z";

export const sampleVersions: AgentVersionOut[] = [
  {
    id: "ver-base",
    agent_id: "agent-1",
    agent_name: "rag-banking-assistant",
    version: "1.0.0",
    model: "fake-model",
    prompt_ref: "sha256:" + "a".repeat(64),
    tools: [{ name: "search_policy", version: "1.0.0" }],
    settings: { temperature: 0 },
    config_hash: "a".repeat(64),
    created_at: CREATED,
  },
  {
    id: "ver-candidate",
    agent_id: "agent-1",
    agent_name: "rag-banking-assistant",
    version: "2.0.0",
    model: "fake-model",
    prompt_ref: "sha256:" + "b".repeat(64),
    tools: [{ name: "search_policy", version: "1.0.0" }],
    settings: { temperature: 0 },
    config_hash: "b".repeat(64),
    created_at: CREATED,
  },
];

export const sampleFixtureSets: FixtureSetOut[] = [
  {
    id: "fs-smoke",
    name: "rag-golden-smoke",
    source: "rag-banking-assistant",
    item_count: 5,
    hash: "c".repeat(64),
    created_at: CREATED,
  },
  {
    id: "fs-all",
    name: "rag-golden-all",
    source: "rag-banking-assistant",
    item_count: 150,
    hash: "d".repeat(64),
    created_at: CREATED,
  },
];

export const sampleSummary: Record<string, unknown> = {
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

export const sampleProvenance: Record<string, unknown> = {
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

export const sampleRegressions = [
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

export const sampleFixedFailures = [
  {
    fixture_id: "fix-003",
    flags: ["outcome_changed", "fixed_failure"],
    explanation_codes: ["outcome_changed", "fixed_failure"],
  },
];

export const sampleExclusions = [
  { fixture_id: "fix-004", side: "candidate", reason: "candidate_timeout" },
];

export const sampleDiffJob: DiffJobOut = {
  id: "diff-succeeded",
  base_version_id: "ver-base",
  candidate_version_id: "ver-candidate",
  fixture_set_id: "fs-smoke",
  status: "succeeded",
  settings: { concurrency: 4 },
  summary: sampleSummary,
  provenance: sampleProvenance,
  exclusions: sampleExclusions,
  regressions: sampleRegressions,
  fixed_failures: sampleFixedFailures,
  error_code: null,
  created_at: CREATED,
  started_at: "2026-12-24T07:10:01Z",
  finished_at: "2026-12-24T07:10:09Z",
};

export const queuedDiffJob: DiffJobOut = {
  id: "diff-queued",
  base_version_id: "ver-base",
  candidate_version_id: "ver-candidate",
  fixture_set_id: "fs-smoke",
  status: "queued",
  settings: { concurrency: 4 },
  summary: null,
  provenance: null,
  exclusions: [],
  regressions: [],
  fixed_failures: [],
  error_code: null,
  created_at: CREATED,
  started_at: null,
  finished_at: null,
};

export const failedDiffJob: DiffJobOut = {
  id: "diff-failed",
  base_version_id: "ver-base",
  candidate_version_id: "ver-candidate",
  fixture_set_id: "fs-smoke",
  status: "failed",
  settings: { concurrency: 4 },
  summary: null,
  provenance: null,
  exclusions: [],
  regressions: [],
  fixed_failures: [],
  error_code: "base_run_failures",
  created_at: CREATED,
  started_at: "2026-12-24T07:10:01Z",
  finished_at: "2026-12-24T07:10:03Z",
};

const BASE_ITEM: DiffItemOut = {
  id: "item-1",
  diff_id: "diff-succeeded",
  fixture_id: "fix-001",
  fixture_name: "q-001",
  base_run_id: "run-base-1",
  candidate_run_id: "run-cand-1",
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
};

export function makeDiffItem(overrides: Partial<DiffItemOut> = {}): DiffItemOut {
  return { ...BASE_ITEM, ...overrides };
}

export const sampleDiffItems: DiffItemOut[] = [
  makeDiffItem(),
  makeDiffItem({
    id: "item-2",
    fixture_id: "fix-002",
    fixture_name: "q-002",
    base_run_id: "run-base-2",
    candidate_run_id: "run-cand-2",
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
  }),
  makeDiffItem({
    id: "item-3",
    fixture_id: "fix-003",
    fixture_name: "q-003",
    base_run_id: "run-base-3",
    candidate_run_id: "run-cand-3",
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
  }),
];
