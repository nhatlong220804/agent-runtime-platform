import { useEffect, useId, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { useApiClient } from "../api/ApiContext";
import { ApiError } from "../api/client";
import type { RunListOut } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { PAGE_SIZE, formatTimestamp, parseOffset } from "../lib/format";
import { RUN_STATUSES, TRIGGER_TYPES, statusMeta } from "../lib/runStatus";

type LoadedState =
  | { key: string; kind: "loaded"; data: RunListOut }
  | { key: string; kind: "error"; code: string; message: string; status: number };

interface FilterValues {
  status: string;
  agent: string;
  trigger: string;
}

function describeError(error: unknown): { code: string; message: string; status: number } {
  if (error instanceof ApiError) {
    return { code: error.code, message: error.message, status: error.status };
  }
  return { code: "unknown_error", message: "Unexpected error loading runs.", status: 0 };
}

export function RunsPage() {
  const client = useApiClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const status = searchParams.get("status") ?? "";
  const agent = searchParams.get("agent") ?? "";
  const trigger = searchParams.get("trigger") ?? "";
  const offset = parseOffset(searchParams.get("offset"));
  const [reloadToken, setReloadToken] = useState(0);
  const requestKey = `${status}|${agent}|${trigger}|${offset}|${reloadToken}`;
  const [outcome, setOutcome] = useState<LoadedState | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    client
      .listRuns(
        {
          status: status || undefined,
          agentName: agent || undefined,
          triggerType: trigger || undefined,
          limit: PAGE_SIZE,
          offset,
        },
        controller.signal
      )
      .then((data) => {
        if (!controller.signal.aborted) {
          setOutcome({ key: requestKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof DOMException && error.name === "AbortError") {
          return;
        }
        setOutcome({ key: requestKey, kind: "error", ...describeError(error) });
      });
    return () => controller.abort();
  }, [client, status, agent, trigger, offset, requestKey]);

  const applyFilters = (values: FilterValues) => {
    const next = new URLSearchParams();
    if (values.status !== "") {
      next.set("status", values.status);
    }
    if (values.agent !== "") {
      next.set("agent", values.agent);
    }
    if (values.trigger !== "") {
      next.set("trigger", values.trigger);
    }
    setSearchParams(next);
  };

  const resetFilters = () => {
    setSearchParams(new URLSearchParams());
  };

  const goToOffset = (nextOffset: number) => {
    const next = new URLSearchParams(searchParams);
    if (nextOffset <= 0) {
      next.delete("offset");
    } else {
      next.set("offset", String(nextOffset));
    }
    setSearchParams(next);
  };

  const current = outcome !== null && outcome.key === requestKey ? outcome : null;

  return (
    <section aria-labelledby="runs-heading" className="page">
      <div className="page-heading">
        <p className="eyebrow">Runs</p>
        <h1 id="runs-heading">Run list</h1>
        <p className="page-intro">
          Browse agent runs by status, agent and trigger, then open a run to
          inspect its event timeline and tool calls.
        </p>
      </div>

      <RunFilterForm
        key={`${status}|${agent}|${trigger}`}
        initial={{ status, agent, trigger }}
        onApply={applyFilters}
        onReset={resetFilters}
      />

      {current === null && (
        <p role="status" className="state-panel">
          Loading runs…
        </p>
      )}

      {current?.kind === "error" && (
        <div role="alert" className="state-panel state-panel-error">
          <h2>Could not load runs</h2>
          <p>{current.message}</p>
          <p className="muted">
            Error code: <code>{current.code}</code>
          </p>
          <button
            type="button"
            className="button button-primary"
            onClick={() => setReloadToken((token) => token + 1)}
          >
            Retry
          </button>
        </div>
      )}

      {current?.kind === "loaded" && (
        <RunResults
          data={current.data}
          offset={offset}
          onPrevious={() => goToOffset(Math.max(0, offset - current.data.limit))}
          onNext={() => goToOffset(offset + current.data.limit)}
        />
      )}
    </section>
  );
}

interface RunFilterFormProps {
  initial: FilterValues;
  onApply: (values: FilterValues) => void;
  onReset: () => void;
}

function RunFilterForm({ initial, onApply, onReset }: RunFilterFormProps) {
  const statusId = useId();
  const agentId = useId();
  const triggerId = useId();
  const [statusInput, setStatusInput] = useState(initial.status);
  const [agentInput, setAgentInput] = useState(initial.agent);
  const [triggerInput, setTriggerInput] = useState(initial.trigger);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onApply({
      status: statusInput,
      agent: agentInput.trim(),
      trigger: triggerInput,
    });
  };

  return (
    <form className="filter-bar" onSubmit={submit} aria-label="Run filters">
      <div className="field">
        <label htmlFor={statusId}>Status</label>
        <select
          id={statusId}
          value={statusInput}
          onChange={(event) => setStatusInput(event.target.value)}
        >
          <option value="">All statuses</option>
          {RUN_STATUSES.map((value) => (
            <option key={value} value={value}>
              {statusMeta(value).label}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor={agentId}>Agent</label>
        <input
          id={agentId}
          type="text"
          value={agentInput}
          placeholder="e.g. rag-banking-assistant"
          onChange={(event) => setAgentInput(event.target.value)}
        />
      </div>
      <div className="field">
        <label htmlFor={triggerId}>Trigger</label>
        <select
          id={triggerId}
          value={triggerInput}
          onChange={(event) => setTriggerInput(event.target.value)}
        >
          <option value="">All triggers</option>
          {TRIGGER_TYPES.map((value) => (
            <option key={value} value={value}>
              {value}
            </option>
          ))}
        </select>
      </div>
      <div className="filter-actions">
        <button type="submit" className="button button-primary">
          Apply filters
        </button>
        <button type="button" className="button" onClick={onReset}>
          Reset filters
        </button>
      </div>
    </form>
  );
}

interface RunResultsProps {
  data: RunListOut;
  offset: number;
  onPrevious: () => void;
  onNext: () => void;
}

function RunResults({ data, offset, onPrevious, onNext }: RunResultsProps) {
  const { items, count, limit } = data;
  const pageSize = limit > 0 ? limit : PAGE_SIZE;
  const totalPages = Math.max(1, Math.ceil(count / pageSize));
  const currentPage = Math.min(totalPages, Math.floor(offset / pageSize) + 1);
  const start = count === 0 ? 0 : offset + 1;
  const end = offset + items.length;
  const summary =
    count === 0
      ? "Showing 0 of 0 runs"
      : `Showing ${start}–${end} of ${count} runs`;

  return (
    <>
      <div className="results-meta" aria-live="polite">
        <span>{summary}</span>
        <span>
          Page {currentPage} of {totalPages}
        </span>
      </div>

      {items.length === 0 ? (
        <p className="state-panel">No runs match these filters.</p>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <caption>Runs</caption>
            <thead>
              <tr>
                <th scope="col">Status</th>
                <th scope="col">Run</th>
                <th scope="col">Agent</th>
                <th scope="col">Trigger</th>
                <th scope="col">Attempt</th>
                <th scope="col">Created</th>
              </tr>
            </thead>
            <tbody>
              {items.map((run) => (
                <tr key={run.id}>
                  <td>
                    <StatusBadge status={run.status} />
                  </td>
                  <td className="mono">
                    <Link to={`/runs/${encodeURIComponent(run.id)}`}>{run.id}</Link>
                  </td>
                  <td>
                    <span className="cell-strong">{run.agent_name}</span>
                    <span className="cell-sub">v{run.agent_version}</span>
                  </td>
                  <td>
                    <span className="cell-strong">{run.trigger_type}</span>
                    {run.trigger_key !== null && (
                      <span className="cell-sub">{run.trigger_key}</span>
                    )}
                  </td>
                  <td>
                    {run.attempt}/{run.max_attempts}
                  </td>
                  <td className="nowrap">
                    <time dateTime={run.created_at}>
                      {formatTimestamp(run.created_at)}
                    </time>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <nav className="pagination" aria-label="Runs pagination">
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
