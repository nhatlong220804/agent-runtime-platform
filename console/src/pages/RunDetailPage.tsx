import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { useApiClient } from "../api/ApiContext";
import type { ApiClient } from "../api/client";
import type {
  RunEventListOut,
  RunEventOut,
  RunOut,
  ToolCallHistoryListOut,
} from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { describeApiError, type DescribedError } from "../lib/errors";
import { sortEventsBySeq } from "../lib/events";
import { formatTimestamp } from "../lib/format";

const EVENT_PAGE_SIZE = 100;
const MAX_EVENT_PAGES = 100;

type RunOutcome =
  | { key: string; kind: "loaded"; data: RunOut }
  | { key: string; kind: "error"; error: DescribedError };
type EventsOutcome =
  | { key: string; kind: "loaded"; data: RunEventOut[] }
  | { key: string; kind: "error"; error: DescribedError };
type ToolCallsOutcome =
  | { key: string; kind: "loaded"; data: ToolCallHistoryListOut }
  | { key: string; kind: "error"; error: DescribedError };

async function loadAllEvents(
  client: ApiClient,
  runId: string,
  signal: AbortSignal
): Promise<RunEventOut[]> {
  const collected: RunEventOut[] = [];
  let afterSeq: number | undefined;
  for (let page = 0; page < MAX_EVENT_PAGES; page += 1) {
    const result: RunEventListOut = await client.listRunEvents(
      runId,
      { limit: EVENT_PAGE_SIZE, afterSeq },
      signal
    );
    collected.push(...result.items);
    if (result.items.length === 0 || collected.length >= result.count) {
      break;
    }
    const nextAfter = Math.max(...result.items.map((item) => item.seq));
    if (afterSeq !== undefined && nextAfter <= afterSeq) {
      break;
    }
    afterSeq = nextAfter;
  }
  return sortEventsBySeq(collected);
}

function isAbort(error: unknown, signal: AbortSignal): boolean {
  return (
    signal.aborted ||
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

export function RunDetailPage() {
  const { runId = "" } = useParams<{ runId: string }>();
  const client = useApiClient();

  const [runReload, setRunReload] = useState(0);
  const [eventsReload, setEventsReload] = useState(0);
  const [toolCallsReload, setToolCallsReload] = useState(0);

  const runKey = `${runId}|${runReload}`;
  const eventsKey = `${runId}|${eventsReload}`;
  const toolCallsKey = `${runId}|${toolCallsReload}`;

  const [runOutcome, setRunOutcome] = useState<RunOutcome | null>(null);
  const [eventsOutcome, setEventsOutcome] = useState<EventsOutcome | null>(null);
  const [toolCallsOutcome, setToolCallsOutcome] = useState<ToolCallsOutcome | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    client
      .getRun(runId, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setRunOutcome({ key: runKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setRunOutcome({
          key: runKey,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading run."),
        });
      });
    return () => controller.abort();
  }, [client, runId, runKey]);

  useEffect(() => {
    const controller = new AbortController();
    loadAllEvents(client, runId, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setEventsOutcome({ key: eventsKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setEventsOutcome({
          key: eventsKey,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading events."),
        });
      });
    return () => controller.abort();
  }, [client, runId, eventsKey]);

  useEffect(() => {
    const controller = new AbortController();
    client
      .listRunToolCalls(runId, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setToolCallsOutcome({ key: toolCallsKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setToolCallsOutcome({
          key: toolCallsKey,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading tool calls."),
        });
      });
    return () => controller.abort();
  }, [client, runId, toolCallsKey]);

  const run = runOutcome !== null && runOutcome.key === runKey ? runOutcome : null;
  const events = eventsOutcome !== null && eventsOutcome.key === eventsKey ? eventsOutcome : null;
  const toolCalls =
    toolCallsOutcome !== null && toolCallsOutcome.key === toolCallsKey ? toolCallsOutcome : null;

  return (
    <section aria-labelledby="run-detail-heading" className="page">
      <nav aria-label="Breadcrumb" className="breadcrumb">
        <Link to="/runs" aria-label="Back to runs">
          Runs
        </Link>
        <span aria-hidden="true">/</span>
        <span className="mono">{runId}</span>
      </nav>
      <div className="page-heading">
        <p className="eyebrow">Run detail</p>
        <h1 id="run-detail-heading">Run detail</h1>
      </div>

      {run === null && (
        <p role="status" className="state-panel">
          Loading run…
        </p>
      )}

      {run?.kind === "error" && (
        <div role="alert" className="state-panel state-panel-error">
          <h2>Could not load run</h2>
          <p>{run.error.message}</p>
          <p className="muted">
            Error code: <code>{run.error.code}</code>
          </p>
          <button
            type="button"
            className="button button-primary"
            onClick={() => setRunReload((token) => token + 1)}
          >
            Retry
          </button>
        </div>
      )}

      {run?.kind === "loaded" && (
        <>
          <RunSummary run={run.data} />
          <EventTimeline
            outcome={events}
            onRetry={() => setEventsReload((token) => token + 1)}
          />
          <ToolCallsSection
            outcome={toolCalls}
            onRetry={() => setToolCallsReload((token) => token + 1)}
          />
        </>
      )}
    </section>
  );
}

function RunSummary({ run }: { run: RunOut }) {
  return (
    <section aria-labelledby="run-summary-heading" className="detail-card">
      <h2 id="run-summary-heading">Status and failure class</h2>
      <dl className="detail-grid">
        <div>
          <dt>Status</dt>
          <dd>
            <StatusBadge status={run.status} />
          </dd>
        </div>
        <div>
          <dt>Agent</dt>
          <dd>
            <span className="cell-strong">{run.agent_name}</span>
            <span className="cell-sub">v{run.agent_version}</span>
          </dd>
        </div>
        <div>
          <dt>Trigger</dt>
          <dd>
            <span className="cell-strong">{run.trigger_type}</span>
            {run.trigger_key !== null && <span className="cell-sub">{run.trigger_key}</span>}
          </dd>
        </div>
        <div>
          <dt>Attempt</dt>
          <dd>
            {run.attempt}/{run.max_attempts}
          </dd>
        </div>
        <div>
          <dt>Error class</dt>
          <dd>
            {run.error_code === null ? "None" : <code>{run.error_code}</code>}
          </dd>
        </div>
        {run.error_message !== null && (
          <div>
            <dt>Error message</dt>
            <dd>{run.error_message}</dd>
          </div>
        )}
        <div>
          <dt>Trace ID</dt>
          <dd className="mono">{run.trace_id ?? "None"}</dd>
        </div>
        <div>
          <dt>Created</dt>
          <dd>
            <time dateTime={run.created_at}>{formatTimestamp(run.created_at)}</time>
          </dd>
        </div>
        <div>
          <dt>Started</dt>
          <dd>
            <time dateTime={run.started_at ?? undefined}>{formatTimestamp(run.started_at)}</time>
          </dd>
        </div>
        <div>
          <dt>Finished</dt>
          <dd>
            <time dateTime={run.finished_at ?? undefined}>{formatTimestamp(run.finished_at)}</time>
          </dd>
        </div>
      </dl>
    </section>
  );
}

interface EventTimelineProps {
  outcome: EventsOutcome | null;
  onRetry: () => void;
}

function EventTimeline({ outcome, onRetry }: EventTimelineProps) {
  return (
    <section aria-labelledby="timeline-heading" className="detail-card">
      <h2 id="timeline-heading">Event timeline</h2>
      {outcome === null && (
        <p role="status" className="state-panel">
          Loading event timeline…
        </p>
      )}
      {outcome?.kind === "error" && (
        <div role="alert" className="state-panel state-panel-error">
          <h3>Could not load event timeline</h3>
          <p>{outcome.error.message}</p>
          <p className="muted">
            Error code: <code>{outcome.error.code}</code>
          </p>
          <button type="button" className="button button-primary" onClick={onRetry}>
            Retry timeline
          </button>
        </div>
      )}
      {outcome?.kind === "loaded" && outcome.data.length === 0 && (
        <p className="state-panel">No events recorded for this run.</p>
      )}
      {outcome?.kind === "loaded" && outcome.data.length > 0 && (
        <ol className="timeline" aria-label="Event timeline">
          {outcome.data.map((event) => (
            <li key={event.seq} className="timeline-item" data-seq={event.seq}>
              <span className="timeline-seq mono">#{event.seq}</span>
              <div className="timeline-body">
                <p className="timeline-head">
                  <span className="timeline-type">{event.type}</span>
                  {(event.from_status !== null || event.to_status !== null) && (
                    <span className="timeline-transition">{`${
                      event.from_status ?? "—"
                    } → ${event.to_status ?? "—"}`}</span>
                  )}
                  {event.attempt !== null && (
                    <span className="timeline-attempt">attempt {event.attempt}</span>
                  )}
                </p>
                {(event.code !== null || event.message !== null) && (
                  <p className="timeline-detail">
                    {event.code !== null && <code>{event.code}</code>}
                    {event.message !== null && <span>{event.message}</span>}
                  </p>
                )}
                <p className="timeline-time">
                  <time dateTime={event.created_at ?? undefined}>
                    {formatTimestamp(event.created_at)}
                  </time>
                </p>
              </div>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

interface ToolCallsSectionProps {
  outcome: ToolCallsOutcome | null;
  onRetry: () => void;
}

function ToolCallsSection({ outcome, onRetry }: ToolCallsSectionProps) {
  return (
    <section aria-labelledby="tool-calls-heading" className="detail-card">
      <h2 id="tool-calls-heading">Tool calls</h2>
      {outcome === null && (
        <p role="status" className="state-panel">
          Loading tool calls…
        </p>
      )}
      {outcome?.kind === "error" && (
        <div role="alert" className="state-panel state-panel-error">
          <h3>Could not load tool calls</h3>
          <p>{outcome.error.message}</p>
          <p className="muted">
            Error code: <code>{outcome.error.code}</code>
          </p>
          <button type="button" className="button button-primary" onClick={onRetry}>
            Retry tool calls
          </button>
        </div>
      )}
      {outcome?.kind === "loaded" && outcome.data.items.length === 0 && (
        <p className="state-panel">No tool calls recorded for this run.</p>
      )}
      {outcome?.kind === "loaded" && outcome.data.items.length > 0 && (
        <div className="table-wrap">
          <table className="data-table">
            <caption>Tool calls</caption>
            <thead>
              <tr>
                <th scope="col">Step</th>
                <th scope="col">Tool</th>
                <th scope="col">Status</th>
                <th scope="col">Policy</th>
                <th scope="col">Latency</th>
                <th scope="col">Output bytes</th>
                <th scope="col">Error</th>
              </tr>
            </thead>
            <tbody>
              {outcome.data.items.map((call) => (
                <tr key={call.id}>
                  <td>{call.step}</td>
                  <td>
                    <span className="cell-strong">{call.tool_name}</span>
                    <span className="cell-sub">v{call.tool_version}</span>
                  </td>
                  <td>{call.status}</td>
                  <td>
                    <span className="cell-strong">{call.policy_effect ?? "—"}</span>
                    {call.reason_code !== null && (
                      <span className="cell-sub">{call.reason_code}</span>
                    )}
                  </td>
                  <td className="nowrap">
                    {call.latency_ms === null ? "—" : `${call.latency_ms} ms`}
                  </td>
                  <td className="nowrap">
                    {call.output_bytes === null ? "—" : `${call.output_bytes} B`}
                  </td>
                  <td>{call.error_code === null ? "—" : <code>{call.error_code}</code>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
