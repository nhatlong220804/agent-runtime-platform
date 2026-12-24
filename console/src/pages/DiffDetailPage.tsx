import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { useApiClient } from "../api/ApiContext";
import type {
  DiffFlaggedItemOut,
  DiffItemListOut,
  DiffItemOut,
  DiffJobOut,
} from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { describeApiError, type DescribedError } from "../lib/errors";
import { PAGE_SIZE, formatTimestamp } from "../lib/format";

const JOB_POLL_MS = 1000;
const FLAG_OPTIONS = [
  "outcome_changed",
  "new_failure",
  "fixed_failure",
  "latency_regression",
  "cost_delta",
] as const;

const SUMMARY_FIELDS: Array<[string, string]> = [
  ["n_fixtures", "Fixtures"],
  ["compared", "Compared"],
  ["excluded", "Excluded"],
  ["outcome_changed", "Outcome changed"],
  ["new_failure", "New failures"],
  ["fixed_failure", "Fixed failures"],
  ["latency_regression", "Latency regressions"],
  ["cost_delta_sum", "Cost delta sum"],
  ["tokens_in_sum", "Tokens in sum"],
  ["tokens_out_sum", "Tokens out sum"],
  ["unknown_cost_n", "Unknown cost"],
  ["unknown_tokens_n", "Unknown tokens"],
  ["answered_base", "Answered base"],
  ["answered_candidate", "Answered candidate"],
  ["base_succeeded", "Base succeeded"],
  ["candidate_succeeded", "Candidate succeeded"],
  ["deadline_reached", "Deadline reached"],
];

type JobOutcome =
  | { diffId: string; kind: "loaded"; data: DiffJobOut }
  | { diffId: string; kind: "error"; error: DescribedError };

type ItemsOutcome =
  | { diffId: string; key: string; kind: "loaded"; data: DiffItemListOut }
  | { diffId: string; key: string; kind: "error"; error: DescribedError };

type CaseOutcome =
  | { key: string; kind: "loaded"; data: DiffItemOut }
  | { key: string; kind: "error"; error: DescribedError };

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isAbort(error: unknown, signal: AbortSignal): boolean {
  return (
    signal.aborted ||
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

function formatScalar(value: unknown): string {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  if (typeof value === "boolean") {
    return value ? "Yes" : "No";
  }
  if (typeof value === "string" || typeof value === "number") {
    return String(value);
  }
  return JSON.stringify(value);
}

function formatTokens(tokens: { tokens_in?: number; tokens_out?: number } | null): string {
  if (tokens === null) {
    return "—";
  }
  return `in ${tokens.tokens_in ?? "—"} / out ${tokens.tokens_out ?? "—"}`;
}

function formatLatencyPair(base: number | null, candidate: number | null): string {
  if (base === null && candidate === null) {
    return "—";
  }
  return `${base ?? "—"} → ${candidate ?? "—"} ms`;
}

export function DiffDetailPage() {
  const { diffId = "" } = useParams<{ diffId: string }>();
  const client = useApiClient();

  const [jobOutcome, setJobOutcome] = useState<JobOutcome | null>(null);
  const [jobReload, setJobReload] = useState(0);
  const [pollTick, setPollTick] = useState(0);

  const [flag, setFlag] = useState("");
  const [offset, setOffset] = useState(0);
  const [itemsReload, setItemsReload] = useState(0);
  const [itemsOutcome, setItemsOutcome] = useState<ItemsOutcome | null>(null);

  const [caseRef, setCaseRef] = useState<string | null>(null);
  const [caseReload, setCaseReload] = useState(0);
  const [caseOutcome, setCaseOutcome] = useState<CaseOutcome | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    let pollTimer: number | undefined;
    client
      .getDiff(diffId, controller.signal)
      .then((data) => {
        if (controller.signal.aborted) {
          return;
        }
        setJobOutcome({ diffId, kind: "loaded", data });
        if (data.status === "queued" || data.status === "running") {
          pollTimer = window.setTimeout(() => setPollTick((tick) => tick + 1), JOB_POLL_MS);
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setJobOutcome({
          diffId,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading diff."),
        });
      });
    return () => {
      controller.abort();
      if (pollTimer !== undefined) {
        window.clearTimeout(pollTimer);
      }
    };
  }, [client, diffId, jobReload, pollTick]);

  const job = jobOutcome !== null && jobOutcome.diffId === diffId ? jobOutcome : null;
  const jobStatus = job?.kind === "loaded" ? job.data.status : "unknown";
  const itemsKey = `${diffId}|${jobStatus}|${offset}|${flag}|${itemsReload}`;

  useEffect(() => {
    if (jobStatus !== "succeeded") {
      return;
    }
    const controller = new AbortController();
    client
      .listDiffItems(
        diffId,
        { limit: PAGE_SIZE, offset, flag: flag === "" ? undefined : flag },
        controller.signal
      )
      .then((data) => {
        if (!controller.signal.aborted) {
          setItemsOutcome({ diffId, key: itemsKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setItemsOutcome({
          diffId,
          key: itemsKey,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading diff items."),
        });
      });
    return () => controller.abort();
  }, [client, diffId, jobStatus, offset, flag, itemsKey]);

  const items =
    itemsOutcome !== null && itemsOutcome.diffId === diffId && itemsOutcome.key === itemsKey
      ? itemsOutcome
      : null;

  const caseKey = caseRef === null ? null : `${diffId}|${caseRef}|${caseReload}`;

  useEffect(() => {
    if (caseRef === null || caseKey === null) {
      return;
    }
    const controller = new AbortController();
    client
      .getDiffItem(diffId, caseRef, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setCaseOutcome({ key: caseKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setCaseOutcome({
          key: caseKey,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading case explanation."),
        });
      });
    return () => controller.abort();
  }, [client, diffId, caseRef, caseKey]);

  const caseCurrent = caseKey !== null && caseOutcome?.key === caseKey ? caseOutcome : null;

  const openCase = (ref: string) => {
    setCaseOutcome(null);
    setCaseRef(ref);
  };

  const closeCase = () => {
    setCaseRef(null);
    setCaseOutcome(null);
  };

  const refreshJob = () => {
    setJobOutcome(null);
    setJobReload((token) => token + 1);
  };

  return (
    <section aria-labelledby="diff-detail-heading" className="page">
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to="/diffs" aria-label="Back to diffs">
          Diffs
        </Link>
        <span aria-hidden="true">/</span>
        <span className="mono">{diffId}</span>
      </nav>
      <div className="page-heading">
        <p className="eyebrow">Diff detail</p>
        <h1 id="diff-detail-heading">Diff detail</h1>
      </div>

      {job === null && (
        <p role="status" className="state-panel">
          Loading diff…
        </p>
      )}

      {job?.kind === "error" && (
        <div role="alert" className="state-panel state-panel-error">
          <h2>Could not load diff</h2>
          <p>{job.error.message}</p>
          <p className="muted">
            Error code: <code>{job.error.code}</code>
          </p>
          <button type="button" className="button button-primary" onClick={refreshJob}>
            Retry
          </button>
        </div>
      )}

      {job?.kind === "loaded" && (
        <>
          <div className="diff-status-row">
            <StatusBadge status={job.data.status} />
            <span className="mono">{job.data.id}</span>
          </div>
          {(job.data.status === "queued" || job.data.status === "running") && (
            <div role="status" className="state-panel">
              <p>
                {job.data.status === "queued"
                  ? "Diff is queued. Results will appear when the worker finishes."
                  : "Diff is running. Results will appear when the worker finishes."}
              </p>
              <p className="muted">
                Base {job.data.base_version_id} → candidate {job.data.candidate_version_id} on{" "}
                {job.data.fixture_set_id}
              </p>
              <button
                type="button"
                className="button"
                onClick={() => setPollTick((tick) => tick + 1)}
              >
                Refresh status
              </button>
            </div>
          )}
          {job.data.status === "failed" && (
            <div role="alert" className="state-panel state-panel-error">
              <h3>Diff failed</h3>
              <p>
                Error code:{" "}
                {job.data.error_code === null ? (
                  "—"
                ) : (
                  <code>{job.data.error_code}</code>
                )}
              </p>
              <p className="muted">
                The diff worker could not complete this comparison. Check the error code and
                the base/candidate versions and fixture set, then create a new diff.
              </p>
              <Link to="/diffs">Go to diffs list</Link>
            </div>
          )}
          {job.data.status === "succeeded" && (
            <>
              <ProvenanceSection job={job.data} />
              <SummarySection job={job.data} />
              <FlaggedSection title="Regressions" items={job.data.regressions} />
              <FlaggedSection title="Fixed failures" items={job.data.fixed_failures} />
              <ExclusionsSection job={job.data} />
              <section aria-labelledby="diff-items-heading" className="detail-card">
                <h2 id="diff-items-heading">Diff items</h2>
                <div className="inline-form">
                  <div className="field">
                    <label htmlFor="diff-flag-filter">Flag filter</label>
                    <select
                      id="diff-flag-filter"
                      value={flag}
                      onChange={(event) => {
                        setFlag(event.target.value);
                        setOffset(0);
                      }}
                    >
                      <option value="">All flags</option>
                      {FLAG_OPTIONS.map((value) => (
                        <option key={value} value={value}>
                          {value}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
                <ItemsBody
                  outcome={items}
                  onRetry={() => setItemsReload((token) => token + 1)}
                  onOpenCase={openCase}
                  onPrevious={() => {
                    if (items?.kind === "loaded") {
                      setOffset(Math.max(0, items.data.offset - items.data.limit));
                    }
                  }}
                  onNext={() => {
                    if (items?.kind === "loaded") {
                      setOffset(items.data.offset + items.data.limit);
                    }
                  }}
                />
              </section>
              {caseRef !== null && (
                <CaseExplanation
                  refValue={caseRef}
                  current={caseCurrent}
                  onClose={closeCase}
                  onRetry={() => {
                    setCaseOutcome(null);
                    setCaseReload((token) => token + 1);
                  }}
                />
              )}
            </>
          )}
        </>
      )}
    </section>
  );
}

function ProvenanceSection({ job }: { job: DiffJobOut }) {
  const provenance = isRecord(job.provenance) ? job.provenance : {};
  const configHashes = isRecord(provenance.config_hashes) ? provenance.config_hashes : {};
  const latencyThreshold = isRecord(provenance.latency_threshold)
    ? provenance.latency_threshold
    : {};
  const environment = isRecord(provenance.environment) ? provenance.environment : {};
  const thresholdText =
    latencyThreshold.min_ms !== undefined || latencyThreshold.relative_percent !== undefined
      ? `${formatScalar(latencyThreshold.min_ms)} ms / ${formatScalar(
          latencyThreshold.relative_percent
        )}%`
      : "—";

  return (
    <section aria-labelledby="diff-provenance-heading" className="detail-card">
      <h2 id="diff-provenance-heading">Provenance</h2>
      <dl className="detail-grid">
        <div>
          <dt>Base config hash</dt>
          <dd className="mono">{formatScalar(configHashes.base)}</dd>
        </div>
        <div>
          <dt>Candidate config hash</dt>
          <dd className="mono">{formatScalar(configHashes.candidate)}</dd>
        </div>
        <div>
          <dt>Fixture hash</dt>
          <dd className="mono">{formatScalar(provenance.fixture_hash)}</dd>
        </div>
        <div>
          <dt>Concurrency</dt>
          <dd>
            {formatScalar(provenance.concurrency)} (base {formatScalar(provenance.concurrency_base)}
            , candidate {formatScalar(provenance.concurrency_candidate)})
          </dd>
        </div>
        <div>
          <dt>Uncontrolled</dt>
          <dd>{formatScalar(provenance.uncontrolled)}</dd>
        </div>
        <div>
          <dt>Latency threshold</dt>
          <dd>{thresholdText}</dd>
        </div>
        <div>
          <dt>Environment</dt>
          <dd>{formatScalar(environment.runner)}</dd>
        </div>
        <div>
          <dt>Timeout seconds</dt>
          <dd>{formatScalar(provenance.timeout_seconds)}</dd>
        </div>
        <div>
          <dt>Max attempts</dt>
          <dd>{formatScalar(provenance.max_attempts)}</dd>
        </div>
        <div>
          <dt>Started</dt>
          <dd>
            <time dateTime={job.started_at ?? undefined}>{formatTimestamp(job.started_at)}</time>
          </dd>
        </div>
        <div>
          <dt>Finished</dt>
          <dd>
            <time dateTime={job.finished_at ?? undefined}>{formatTimestamp(job.finished_at)}</time>
          </dd>
        </div>
      </dl>
    </section>
  );
}

function SummarySection({ job }: { job: DiffJobOut }) {
  const summary = isRecord(job.summary) ? job.summary : {};
  return (
    <section aria-labelledby="diff-summary-heading" className="detail-card">
      <h2 id="diff-summary-heading">Summary</h2>
      <dl className="detail-grid">
        {SUMMARY_FIELDS.map(([key, label]) => (
          <div key={key}>
            <dt>{label}</dt>
            <dd>{formatScalar(summary[key])}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

function FlaggedSection({ title, items }: { title: string; items: DiffFlaggedItemOut[] }) {
  const headingId = `diff-${title.toLowerCase().replace(/\s+/g, "-")}-heading`;
  return (
    <section aria-labelledby={headingId} className="detail-card">
      <h2 id={headingId}>{title}</h2>
      {items.length === 0 ? (
        <p className="state-panel">No {title.toLowerCase()}.</p>
      ) : (
        <ul className="plain-list">
          {items.map((item) => (
            <li key={item.fixture_id} className="flagged-row">
              <span className="mono cell-strong">{item.fixture_id}</span>
              <div className="chip-row">
                <span className="cell-sub">Flags</span>
                {item.flags.length === 0 ? (
                  <span>—</span>
                ) : (
                  item.flags.map((flagValue) => (
                    <span key={flagValue} className="chip">
                      {flagValue}
                    </span>
                  ))
                )}
              </div>
              <div className="chip-row">
                <span className="cell-sub">Codes</span>
                {item.explanation_codes.length === 0 ? (
                  <span>—</span>
                ) : (
                  item.explanation_codes.map((code) => (
                    <span key={code} className="chip">
                      {code}
                    </span>
                  ))
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function ExclusionsSection({ job }: { job: DiffJobOut }) {
  return (
    <section aria-labelledby="diff-exclusions-heading" className="detail-card">
      <h2 id="diff-exclusions-heading">Exclusions</h2>
      {job.exclusions.length === 0 ? (
        <p className="state-panel">No exclusions.</p>
      ) : (
        <ul className="plain-list">
          {job.exclusions.map((exclusion) => (
            <li key={`${exclusion.fixture_id}|${exclusion.side}|${exclusion.reason}`}>
              <span className="mono cell-strong">{exclusion.fixture_id}</span>{" "}
              <span className="chip">{exclusion.side}</span>{" "}
              <span className="chip">{exclusion.reason}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

interface ItemsBodyProps {
  outcome: ItemsOutcome | null;
  onRetry: () => void;
  onOpenCase: (fixtureId: string) => void;
  onPrevious: () => void;
  onNext: () => void;
}

function ItemsBody({ outcome, onRetry, onOpenCase, onPrevious, onNext }: ItemsBodyProps) {
  if (outcome === null) {
    return (
      <p role="status" className="state-panel">
        Loading diff items…
      </p>
    );
  }
  if (outcome.kind === "error") {
    return (
      <div role="alert" className="state-panel state-panel-error">
        <h3>Could not load diff items</h3>
        <p>{outcome.error.message}</p>
        <p className="muted">
          Error code: <code>{outcome.error.code}</code>
        </p>
        <button type="button" className="button button-primary" onClick={onRetry}>
          Retry items
        </button>
      </div>
    );
  }
  const { items, count, limit, offset } = outcome.data;
  const pageSize = limit > 0 ? limit : PAGE_SIZE;
  const totalPages = Math.max(1, Math.ceil(count / pageSize));
  const currentPage = Math.min(totalPages, Math.floor(offset / pageSize) + 1);
  const start = count === 0 ? 0 : offset + 1;
  const end = offset + items.length;
  const summaryText = count === 0 ? "Showing 0 of 0 items" : `Showing ${start}–${end} of ${count} items`;

  return (
    <>
      <div className="results-meta" aria-live="polite">
        <span>{summaryText}</span>
        <span>
          Page {currentPage} of {totalPages}
        </span>
      </div>
      {items.length === 0 ? (
        <p className="state-panel">No items match this filter.</p>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <caption>Diff items</caption>
            <thead>
              <tr>
                <th scope="col">Fixture</th>
                <th scope="col">Base outcome</th>
                <th scope="col">Candidate outcome</th>
                <th scope="col">Latency</th>
                <th scope="col">Cost</th>
                <th scope="col">Flags</th>
                <th scope="col">Case</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => {
                const name = item.fixture_name ?? item.fixture_id;
                return (
                  <tr key={item.id}>
                    <td>
                      <span className="cell-strong">{name}</span>
                      <span className="cell-sub mono">{item.fixture_id}</span>
                    </td>
                    <td>{item.outcome_base ?? "—"}</td>
                    <td>{item.outcome_candidate ?? "—"}</td>
                    <td className="nowrap">
                      {formatLatencyPair(item.latency_base_ms, item.latency_candidate_ms)}
                    </td>
                    <td className="nowrap">
                      <span className="pair">
                        <span>{item.cost_base ?? "—"}</span>
                        <span aria-hidden="true">→</span>
                        <span>{item.cost_candidate ?? "—"}</span>
                      </span>
                    </td>
                    <td>
                      {item.flags.length === 0 ? (
                        <span>—</span>
                      ) : (
                        <span className="chip-row">
                          {item.flags.map((flagValue) => (
                            <span key={flagValue} className="chip">
                              {flagValue}
                            </span>
                          ))}
                        </span>
                      )}
                      {item.explanation_codes.length > 0 && (
                        <span className="cell-sub">{item.explanation_codes.join(", ")}</span>
                      )}
                    </td>
                    <td>
                      <button
                        type="button"
                        className="button"
                        aria-label={`Explain ${name}`}
                        onClick={() => onOpenCase(item.fixture_id)}
                      >
                        Explain
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      <nav className="pagination" aria-label="Diff items pagination">
        <button
          type="button"
          className="button"
          onClick={onPrevious}
          disabled={offset <= 0}
        >
          Previous page
        </button>
        <button
          type="button"
          className="button"
          onClick={onNext}
          disabled={offset + pageSize >= count}
        >
          Next page
        </button>
      </nav>
    </>
  );
}

interface CaseExplanationProps {
  refValue: string;
  current: CaseOutcome | null;
  onClose: () => void;
  onRetry: () => void;
}

function CaseExplanation({ refValue, current, onClose, onRetry }: CaseExplanationProps) {
  const name =
    current?.kind === "loaded"
      ? current.data.fixture_name ?? current.data.fixture_id
      : refValue;
  const heading = current?.kind === "loaded" ? `Case explanation: ${name}` : "Case explanation";

  return (
    <section aria-labelledby="case-explanation-heading" className="detail-card case-card">
      <div className="case-head">
        <h2 id="case-explanation-heading">{heading}</h2>
        <button type="button" className="button" onClick={onClose}>
          Close explanation
        </button>
      </div>
      {current === null && (
        <p role="status" className="state-panel">
          Loading case explanation…
        </p>
      )}
      {current?.kind === "error" && (
        <div role="alert" className="state-panel state-panel-error">
          <h3>Could not load case explanation</h3>
          <p>{current.error.message}</p>
          <p className="muted">
            Error code: <code>{current.error.code}</code>
          </p>
          <button type="button" className="button button-primary" onClick={onRetry}>
            Retry case
          </button>
        </div>
      )}
      {current?.kind === "loaded" && (
        <dl className="detail-grid">
          <div>
            <dt>Fixture</dt>
            <dd>
              <span className="cell-strong">{current.data.fixture_name ?? current.data.fixture_id}</span>
              <span className="cell-sub mono">{current.data.fixture_id}</span>
            </dd>
          </div>
          <div>
            <dt>Outcomes</dt>
            <dd>
              {current.data.outcome_base ?? "—"} → {current.data.outcome_candidate ?? "—"}
            </dd>
          </div>
          <div>
            <dt>Base run</dt>
            <dd>
              {current.data.base_run_id === null ? (
                "—"
              ) : (
                <Link to={`/runs/${encodeURIComponent(current.data.base_run_id)}`}>
                  {current.data.base_run_id}
                </Link>
              )}
            </dd>
          </div>
          <div>
            <dt>Candidate run</dt>
            <dd>
              {current.data.candidate_run_id === null ? (
                "—"
              ) : (
                <Link to={`/runs/${encodeURIComponent(current.data.candidate_run_id)}`}>
                  {current.data.candidate_run_id}
                </Link>
              )}
            </dd>
          </div>
          <div>
            <dt>Latency</dt>
            <dd>
              {formatLatencyPair(
                current.data.latency_base_ms,
                current.data.latency_candidate_ms
              )}
            </dd>
          </div>
          <div>
            <dt>Cost</dt>
            <dd className="pair">
              <span>{current.data.cost_base ?? "—"}</span>
              <span aria-hidden="true">→</span>
              <span>{current.data.cost_candidate ?? "—"}</span>
            </dd>
          </div>
          <div>
            <dt>Tokens base</dt>
            <dd>{formatTokens(current.data.tokens_base)}</dd>
          </div>
          <div>
            <dt>Tokens candidate</dt>
            <dd>{formatTokens(current.data.tokens_candidate)}</dd>
          </div>
          <div>
            <dt>Flags</dt>
            <dd className="chip-row">
              {current.data.flags.length === 0 ? (
                <span>None</span>
              ) : (
                current.data.flags.map((flagValue) => (
                  <span key={flagValue} className="chip">
                    {flagValue}
                  </span>
                ))
              )}
            </dd>
          </div>
          <div>
            <dt>Explanation codes</dt>
            <dd className="chip-row">
              {current.data.explanation_codes.length === 0 ? (
                <span>None</span>
              ) : (
                current.data.explanation_codes.map((code) => (
                  <span key={code} className="chip">
                    {code}
                  </span>
                ))
              )}
            </dd>
          </div>
          {current.data.excluded_side !== null && (
            <div>
              <dt>Excluded side</dt>
              <dd>{current.data.excluded_side}</dd>
            </div>
          )}
          {current.data.exclusion_reason !== null && (
            <div>
              <dt>Exclusion reason</dt>
              <dd>{current.data.exclusion_reason}</dd>
            </div>
          )}
        </dl>
      )}
    </section>
  );
}
