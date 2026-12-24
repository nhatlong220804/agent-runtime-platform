import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { useApiClient } from "../api/ApiContext";
import type { ApiClient } from "../api/client";
import type { RunEventOut, RunOut } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { describeApiError, type DescribedError } from "../lib/errors";

const AGENT_NAME = "agent-demo";
const AGENT_VERSION = "m7";
const EXAMPLE_PROMPT =
  "What is the late payment fee, and which accounts are more than 30 days past due? Use the tools.";
const TERMINAL_STATUSES = new Set([
  "succeeded",
  "failed",
  "timed_out",
  "cancelled",
  "blocked",
]);

type Phase = "idle" | "submitting" | "streaming" | "done";

function newIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `agent-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

function isAbort(error: unknown, signal: AbortSignal): boolean {
  return (
    signal.aborted ||
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

const EVENT_PAGE_SIZE = 100;
const MAX_EVENT_PAGES = 100;

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      resolve();
    });
  });
}

async function loadAllEvents(
  client: ApiClient,
  runId: string,
  signal: AbortSignal
): Promise<RunEventOut[]> {
  const collected: RunEventOut[] = [];
  let afterSeq: number | undefined;
  for (let page = 0; page < MAX_EVENT_PAGES; page += 1) {
    const result = await client.listRunEvents(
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
  return collected;
}

function mergeEvents(previous: RunEventOut[], incoming: RunEventOut[]): RunEventOut[] {
  const bySeq = new Map<number, RunEventOut>();
  for (const event of previous) {
    bySeq.set(event.seq, event);
  }
  for (const event of incoming) {
    bySeq.set(event.seq, event);
  }
  return [...bySeq.values()].sort((a, b) => a.seq - b.seq);
}

function detailText(event: RunEventOut, key: string): string | null {
  const value = event.details[key];
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return String(value);
  }
  if (Array.isArray(value)) {
    const parts = value.filter((item): item is string => typeof item === "string");
    return parts.length > 0 ? parts.join(", ") : null;
  }
  return null;
}

function TraceCard({ event }: { event: RunEventOut }) {
  const step = detailText(event, "step");
  const rows: Array<[string, string]> = [];

  if (event.type === "agent.model_call") {
    rows.push(["Model", detailText(event, "model") ?? "-"]);
    rows.push(["Messages sent", detailText(event, "message_count") ?? "-"]);
    rows.push(["Tools advertised", detailText(event, "tool_count") ?? "-"]);
  } else if (event.type === "agent.model_response") {
    const tools = detailText(event, "tool_names");
    if (tools !== null) {
      rows.push(["Requested tools", tools]);
    }
    const tokensIn = detailText(event, "prompt_tokens");
    const tokensOut = detailText(event, "completion_tokens");
    if (tokensIn !== null || tokensOut !== null) {
      rows.push(["Tokens in / out", `${tokensIn ?? "-"} / ${tokensOut ?? "-"}`]);
    }
    const preview = detailText(event, "text_preview");
    if (preview !== null && preview !== "") {
      rows.push(["Text preview", preview]);
    }
  } else if (event.type === "tool.requested") {
    rows.push(["Tool", detailText(event, "tool_name") ?? "-"]);
    rows.push(["Arguments (preview)", detailText(event, "arguments_preview") ?? "-"]);
  } else if (event.type === "tool.result") {
    rows.push(["Tool", detailText(event, "tool_name") ?? "-"]);
    rows.push(["Outcome", event.code ?? detailText(event, "outcome") ?? "-"]);
    const policyEffect = detailText(event, "policy_effect");
    const policyRule = detailText(event, "policy_rule_id");
    if (policyEffect !== null || policyRule !== null) {
      rows.push(["Policy", `${policyEffect ?? "-"}${policyRule === null ? "" : ` (${policyRule})`}`]);
    }
    const latency = detailText(event, "latency_ms");
    if (latency !== null) {
      rows.push(["Latency", `${latency} ms`]);
    }
    const audit = detailText(event, "audit_id");
    if (audit !== null) {
      rows.push(["Audit id", audit]);
    }
    const preview = detailText(event, "preview");
    if (preview !== null) {
      rows.push(["Result (preview)", preview]);
    }
  } else if (event.type === "agent.answer") {
    rows.push(["Answer (preview)", detailText(event, "answer_preview") ?? "-"]);
    rows.push(["Tool calls", detailText(event, "tool_calls") ?? "0"]);
  } else {
    if (event.message !== null) {
      rows.push(["Message", event.message]);
    }
    if (event.code !== null) {
      rows.push(["Code", event.code]);
    }
    if (event.to_status !== null) {
      rows.push(["Status", `${event.from_status ?? "-"} → ${event.to_status}`]);
    }
  }

  const title =
    event.type === "tool.requested" || event.type === "tool.result"
      ? `${event.type} · ${detailText(event, "tool_name") ?? "tool"}`
      : step !== null
        ? `${event.type} · step ${step}`
        : event.type;
  const isAgent =
    event.type.startsWith("agent.") || event.type.startsWith("tool.");
  return (
    <li
      className={`trace-card${isAgent ? " trace-card--agent" : ""}`}
      data-event-type={event.type}
    >
      <div className="trace-card-head">
        <span className="trace-seq mono">#{event.seq}</span>
        <span className="trace-title">{title}</span>
        {event.attempt !== null && (
          <span className="chip">attempt {event.attempt}</span>
        )}
      </div>
      {rows.length > 0 && (
        <dl className="trace-grid">
          {rows.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd className="mono trace-value">{value}</dd>
            </div>
          ))}
        </dl>
      )}
    </li>
  );
}

function FinalAnswer({ run }: { run: RunOut }) {
  const output = run.output;
  const answer =
    output !== null && typeof output.answer === "string" ? output.answer : null;
  const model = output !== null && typeof output.model === "string" ? output.model : null;
  const steps = output !== null && typeof output.steps === "number" ? output.steps : null;
  const toolCalls =
    output !== null && typeof output.tool_calls === "number" ? output.tool_calls : null;
  const usage =
    output !== null && output.usage !== null && typeof output.usage === "object"
      ? (output.usage as Record<string, unknown>)
      : null;

  if (run.status === "blocked") {
    return (
      <div role="status" className="state-panel">
        <h2>Run blocked on approval</h2>
        <p>
          A tool call requires human approval. Approval resume for the LLM agent is not wired
          in this demo; the trace above shows the pending tool request.
        </p>
      </div>
    );
  }
  if (run.error_code !== null || run.status === "failed" || run.status === "timed_out") {
    return (
      <div role="alert" className="state-panel state-panel-error">
        <h2>Agent run did not answer</h2>
        <p>
          Status <code>{run.status}</code>
          {run.error_code !== null && (
            <>
              {" "}
              · error <code>{run.error_code}</code>
            </>
          )}
        </p>
        {run.error_message !== null && <p>{run.error_message}</p>}
      </div>
    );
  }
  if (answer === null) {
    return null;
  }
  return (
    <article aria-labelledby="final-answer-heading" className="detail-card answer-card">
      <h2 id="final-answer-heading">Final answer</h2>
      <p className="answer-text" data-testid="final-answer">
        {answer}
      </p>
      <dl className="detail-grid">
        {model !== null && (
          <div>
            <dt>Model</dt>
            <dd className="mono">{model}</dd>
          </div>
        )}
        {steps !== null && (
          <div>
            <dt>Model steps</dt>
            <dd>{steps}</dd>
          </div>
        )}
        {toolCalls !== null && (
          <div>
            <dt>Tool calls</dt>
            <dd>{toolCalls}</dd>
          </div>
        )}
        {usage !== null && (
          <div>
            <dt>Tokens in / out</dt>
            <dd>
              {String(usage.prompt_tokens ?? "-")} / {String(usage.completion_tokens ?? "-")}
            </dd>
          </div>
        )}
      </dl>
    </article>
  );
}

export function AgentPage() {
  const client = useApiClient();
  const [prompt, setPrompt] = useState("");
  const [maxSteps, setMaxSteps] = useState(5);
  const [phase, setPhase] = useState<Phase>("idle");
  const [submitError, setSubmitError] = useState<DescribedError | null>(null);
  const [run, setRun] = useState<RunOut | null>(null);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const [events, setEvents] = useState<RunEventOut[]>([]);
  const [streamWarning, setStreamWarning] = useState<string | null>(null);

  useEffect(() => {
    if (activeRunId === null) {
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;

    const streamTask = client
      .streamRunEvents(activeRunId, { afterSeq: 0 }, (event) => {
        if (!signal.aborted) {
          setEvents((previous) => mergeEvents(previous, [event]));
        }
      }, signal)
      .catch((error: unknown) => {
        if (isAbort(error, signal)) {
          return;
        }
        setStreamWarning(
          describeApiError(error, "Live event stream disconnected.").message
        );
      });

    const pollTask = (async () => {
      for (let attempt = 0; attempt < 1500 && !signal.aborted; attempt += 1) {
        try {
          const current = await client.getRun(activeRunId, signal);
          if (signal.aborted) {
            return;
          }
          setRun(current);
          if (TERMINAL_STATUSES.has(current.status)) {
            const history = await loadAllEvents(client, activeRunId, signal);
            if (!signal.aborted) {
              setEvents((previous) => mergeEvents(previous, history));
              setPhase("done");
            }
            controller.abort();
            return;
          }
        } catch (error: unknown) {
          if (isAbort(error, signal)) {
            return;
          }
          setStreamWarning(
            describeApiError(error, "Could not refresh run status.").message
          );
        }
        await sleep(400, signal);
      }
    })();

    return () => {
      controller.abort();
      void streamTask;
      void pollTask;
    };
  }, [client, activeRunId]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = prompt.trim();
    if (trimmed === "") {
      setSubmitError({ code: "blank_prompt", message: "Enter a prompt first.", status: 0 });
      return;
    }
    setPhase("submitting");
    setSubmitError(null);
    setStreamWarning(null);
    setRun(null);
    setEvents([]);
    setActiveRunId(null);
    try {
      const created = await client.createRun(
        {
          agent_name: AGENT_NAME,
          agent_version: AGENT_VERSION,
          input: { prompt: trimmed, max_steps: maxSteps },
        },
        newIdempotencyKey()
      );
      setRun(created);
      setActiveRunId(created.id);
      setPhase("streaming");
    } catch (error: unknown) {
      setSubmitError(
        describeApiError(error, "Unexpected error creating the agent run.")
      );
      setPhase("idle");
    }
  }

  const busy = phase === "submitting";
  const streaming = phase === "streaming";

  return (
    <section aria-labelledby="agent-heading" className="page">
      <div className="page-heading">
        <p className="eyebrow">Transparent LLM agent demo</p>
        <h1 id="agent-heading">Agent</h1>
        <p className="muted">
          Type a prompt. The worker calls the configured OpenAI-compatible model, routes every
          tool request through the platform ToolGateway (registry, schema, policy, audit) and
          streams the structured trace below. Hidden reasoning is never requested or shown.
        </p>
      </div>

      <form className="agent-form detail-card" onSubmit={handleSubmit}>
        <label htmlFor="agent-prompt" className="cell-strong">
          Prompt
        </label>
        <textarea
          id="agent-prompt"
          className="agent-prompt"
          rows={4}
          maxLength={8000}
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          placeholder="Ask about the late fee policy or the demo ledger…"
        />
        <div className="agent-form-row">
          <label htmlFor="agent-max-steps">
            Max model steps{" "}
            <select
              id="agent-max-steps"
              value={maxSteps}
              onChange={(event) => setMaxSteps(Number(event.target.value))}
            >
              {[2, 3, 4, 5, 6, 7, 8].map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="button"
            onClick={() => setPrompt(EXAMPLE_PROMPT)}
            disabled={busy}
          >
            Use example prompt
          </button>
          <button
            type="submit"
            className="button button-primary"
            disabled={busy || prompt.trim() === ""}
          >
            {busy ? "Starting run…" : streaming ? "Run again" : "Run agent"}
          </button>
        </div>
        <p className="muted">
          Tools available to the model come from registered MCP servers. Model provider URL
          and API key are worker environment settings and never reach the browser.
        </p>
      </form>

      {submitError !== null && (
        <div role="alert" className="state-panel state-panel-error">
          <h2>Could not start the run</h2>
          <p>{submitError.message}</p>
          <p className="muted">
            Error code: <code>{submitError.code}</code>
          </p>
        </div>
      )}

      {run !== null && (
        <section aria-labelledby="agent-run-heading" className="detail-card">
          <h2 id="agent-run-heading">Current run</h2>
          <dl className="detail-grid">
            <div>
              <dt>Status</dt>
              <dd>
                <StatusBadge status={run.status} />
              </dd>
            </div>
            <div>
              <dt>Run</dt>
              <dd>
                <Link to={`/runs/${run.id}`} className="mono">
                  {run.id}
                </Link>
              </dd>
            </div>
            <div>
              <dt>Agent</dt>
              <dd>
                {run.agent_name} v{run.agent_version}
              </dd>
            </div>
            <div>
              <dt>Model call budget</dt>
              <dd>up to {String(run.input.max_steps ?? 5)} steps</dd>
            </div>
          </dl>
          {streamWarning !== null && (
            <p role="status" className="muted">
              Live stream note: {streamWarning}
            </p>
          )}
          {phase === "submitting" && (
            <p role="status" className="muted">
              Creating run…
            </p>
          )}
        </section>
      )}

      {run !== null && phase === "done" && <FinalAnswer run={run} />}

      {run !== null && (
        <section aria-labelledby="trace-heading" className="detail-card">
          <h2 id="trace-heading">Live structured trace</h2>
          <p className="muted">
            SSE stream of persisted events — model calls, tool requests/results with policy
            decisions, and the final answer. Token streaming and hidden chain-of-thought are not
            shown.
          </p>
          {events.length === 0 ? (
            <p role="status" className="state-panel">
              {streaming ? "Waiting for trace events…" : "No trace events recorded."}
            </p>
          ) : (
            <ol className="trace-list" aria-label="Agent trace events">
              {events.map((event) => (
                <TraceCard key={event.seq} event={event} />
              ))}
            </ol>
          )}
        </section>
      )}
    </section>
  );
}
