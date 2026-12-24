import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router-dom";

import { useApiClient } from "../api/ApiContext";
import type {
  AgentVersionListOut,
  DiffJobListOut,
  FixtureSetListOut,
} from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { describeApiError, type DescribedError } from "../lib/errors";
import { formatTimestamp } from "../lib/format";

type Loaded<T> = { key: string; kind: "loaded"; data: T };
type Failed = { key: string; kind: "error"; error: DescribedError };
type Outcome<T> = Loaded<T> | Failed;

interface CreateError {
  message: string;
  code: string | null;
}

function isAbort(error: unknown, signal: AbortSignal): boolean {
  return (
    signal.aborted ||
    (error instanceof DOMException && error.name === "AbortError") ||
    (error instanceof Error && error.name === "AbortError")
  );
}

export function DiffsPage() {
  const client = useApiClient();
  const navigate = useNavigate();

  const [agentInput, setAgentInput] = useState("rag-banking-assistant");
  const [versionsAgent, setVersionsAgent] = useState("rag-banking-assistant");
  const [versionsReload, setVersionsReload] = useState(0);
  const [fixturesReload, setFixturesReload] = useState(0);
  const [diffsReload, setDiffsReload] = useState(0);

  const [versionsOutcome, setVersionsOutcome] = useState<Outcome<AgentVersionListOut> | null>(
    null
  );
  const [fixturesOutcome, setFixturesOutcome] = useState<Outcome<FixtureSetListOut> | null>(
    null
  );
  const [diffsOutcome, setDiffsOutcome] = useState<Outcome<DiffJobListOut> | null>(null);

  const [baseId, setBaseId] = useState("");
  const [candidateId, setCandidateId] = useState("");
  const [fixtureSetId, setFixtureSetId] = useState("");
  const [concurrencyInput, setConcurrencyInput] = useState("4");
  const [createError, setCreateError] = useState<CreateError | null>(null);
  const [creating, setCreating] = useState(false);

  const versionsKey = `${versionsAgent}|${versionsReload}`;
  const fixturesKey = `fixtures|${fixturesReload}`;
  const diffsKey = `diffs|${diffsReload}`;

  useEffect(() => {
    const controller = new AbortController();
    client
      .listAgentVersions(versionsAgent, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setVersionsOutcome({ key: versionsKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setVersionsOutcome({
          key: versionsKey,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading versions."),
        });
      });
    return () => controller.abort();
  }, [client, versionsAgent, versionsKey]);

  useEffect(() => {
    const controller = new AbortController();
    client
      .listFixtureSets(controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setFixturesOutcome({ key: fixturesKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setFixturesOutcome({
          key: fixturesKey,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading fixture sets."),
        });
      });
    return () => controller.abort();
  }, [client, fixturesKey]);

  useEffect(() => {
    const controller = new AbortController();
    client
      .listDiffs({}, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) {
          setDiffsOutcome({ key: diffsKey, kind: "loaded", data });
        }
      })
      .catch((error: unknown) => {
        if (isAbort(error, controller.signal)) {
          return;
        }
        setDiffsOutcome({
          key: diffsKey,
          kind: "error",
          error: describeApiError(error, "Unexpected error loading diffs."),
        });
      });
    return () => controller.abort();
  }, [client, diffsKey]);

  const versions =
    versionsOutcome !== null && versionsOutcome.key === versionsKey ? versionsOutcome : null;
  const fixtures =
    fixturesOutcome !== null && fixturesOutcome.key === fixturesKey ? fixturesOutcome : null;
  const diffs = diffsOutcome !== null && diffsOutcome.key === diffsKey ? diffsOutcome : null;

  const loadVersions = () => {
    const nextAgent = agentInput.trim();
    if (nextAgent === "") {
      setVersionsAgent("");
      setVersionsOutcome(null);
      return;
    }
    setBaseId("");
    setCandidateId("");
    setVersionsAgent(nextAgent);
    setVersionsReload((token) => token + 1);
  };

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setCreateError(null);
    if (baseId === "" || candidateId === "" || fixtureSetId === "") {
      setCreateError({
        message: "Select a base version, candidate version and fixture set.",
        code: null,
      });
      return;
    }
    if (baseId === candidateId) {
      setCreateError({
        message: "Base and candidate versions must be different.",
        code: null,
      });
      return;
    }
    const concurrency = Number(concurrencyInput);
    if (!Number.isInteger(concurrency) || concurrency < 1 || concurrency > 32) {
      setCreateError({
        message: "Concurrency must be a whole number between 1 and 32.",
        code: null,
      });
      return;
    }
    setCreating(true);
    try {
      const created = await client.createDiff({
        base_version_id: baseId,
        candidate_version_id: candidateId,
        fixture_set_id: fixtureSetId,
        settings: { concurrency },
      });
      navigate(`/diffs/${encodeURIComponent(created.diff_id)}`);
    } catch (error: unknown) {
      const described = describeApiError(error, "Unexpected error creating diff.");
      setCreateError({ message: described.message, code: described.code });
      setCreating(false);
    }
  };

  const versionLabel = (versionId: string) => {
    const found =
      versions?.kind === "loaded"
        ? versions.data.items.find((version) => version.id === versionId)
        : undefined;
    return found ? found.version : versionId;
  };

  const fixtureSetLabel = (setId: string) => {
    const found =
      fixtures?.kind === "loaded"
        ? fixtures.data.items.find((fixtureSet) => fixtureSet.id === setId)
        : undefined;
    return found ? found.name : setId;
  };

  return (
    <section aria-labelledby="diffs-heading" className="page">
      <div className="page-heading">
        <p className="eyebrow">Diffs</p>
        <h1 id="diffs-heading">Version diffs</h1>
        <p className="page-intro">
          Compare two immutable agent versions on the same fixture set under
          controlled settings and review paired regressions.
        </p>
      </div>

      <section aria-labelledby="versions-heading" className="detail-card">
        <h2 id="versions-heading">Available versions</h2>
        <div className="inline-form">
          <div className="field">
            <label htmlFor="diffs-agent-name">Agent name</label>
            <input
              id="diffs-agent-name"
              type="text"
              value={agentInput}
              onChange={(event) => setAgentInput(event.target.value)}
            />
          </div>
          <button type="button" className="button" onClick={loadVersions}>
            Load versions
          </button>
        </div>
        {versions === null && (
          <p role="status" className="state-panel">
            Loading versions…
          </p>
        )}
        {versions?.kind === "error" && (
          <div role="alert" className="state-panel state-panel-error">
            <h3>Could not load versions</h3>
            <p>{versions.error.message}</p>
            <p className="muted">
              Error code: <code>{versions.error.code}</code>
            </p>
            <button
              type="button"
              className="button button-primary"
              onClick={() => setVersionsReload((token) => token + 1)}
            >
              Retry versions
            </button>
          </div>
        )}
        {versions?.kind === "loaded" && versions.data.items.length === 0 && (
          <p className="state-panel">No versions registered for this agent.</p>
        )}
        {versions?.kind === "loaded" && versions.data.items.length > 0 && (
          <ul className="compact-list">
            {versions.data.items.map((version) => (
              <li key={version.id}>
                <span className="cell-strong">{version.version}</span>
                <span className="cell-sub">
                  {version.model} · prompt {version.prompt_ref.slice(0, 20)}… · hash{" "}
                  {version.config_hash.slice(0, 12)}…
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-labelledby="create-diff-heading" className="detail-card">
        <h2 id="create-diff-heading">Create diff</h2>
        <form className="filter-bar" onSubmit={submit} aria-label="Create diff">
          <div className="field">
            <label htmlFor="diff-base-version">Base version</label>
            <select
              id="diff-base-version"
              value={baseId}
              onChange={(event) => setBaseId(event.target.value)}
            >
              <option value="">Select base version</option>
              {versions?.kind === "loaded" &&
                versions.data.items.map((version) => (
                  <option key={version.id} value={version.id}>
                    {version.version} ({version.model})
                  </option>
                ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="diff-candidate-version">Candidate version</label>
            <select
              id="diff-candidate-version"
              value={candidateId}
              onChange={(event) => setCandidateId(event.target.value)}
            >
              <option value="">Select candidate version</option>
              {versions?.kind === "loaded" &&
                versions.data.items.map((version) => (
                  <option key={version.id} value={version.id}>
                    {version.version} ({version.model})
                  </option>
                ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="diff-fixture-set">Fixture set</label>
            <select
              id="diff-fixture-set"
              value={fixtureSetId}
              onChange={(event) => setFixtureSetId(event.target.value)}
            >
              <option value="">Select fixture set</option>
              {fixtures?.kind === "loaded" &&
                fixtures.data.items.map((fixtureSet) => (
                  <option key={fixtureSet.id} value={fixtureSet.id}>
                    {fixtureSet.name} ({fixtureSet.item_count} items)
                  </option>
                ))}
            </select>
          </div>
          <div className="field field-narrow">
            <label htmlFor="diff-concurrency">Concurrency</label>
            <input
              id="diff-concurrency"
              type="number"
              min={1}
              max={32}
              step={1}
              value={concurrencyInput}
              onChange={(event) => setConcurrencyInput(event.target.value)}
            />
          </div>
          <div className="filter-actions">
            <button
              type="submit"
              className="button button-primary"
              disabled={creating}
            >
              Create diff
            </button>
          </div>
        </form>
        {fixtures === null && (
          <p role="status" className="state-panel">
            Loading fixture sets…
          </p>
        )}
        {fixtures?.kind === "error" && (
          <div role="alert" className="state-panel state-panel-error">
            <h3>Could not load fixture sets</h3>
            <p>{fixtures.error.message}</p>
            <p className="muted">
              Error code: <code>{fixtures.error.code}</code>
            </p>
            <button
              type="button"
              className="button button-primary"
              onClick={() => setFixturesReload((token) => token + 1)}
            >
              Retry fixture sets
            </button>
          </div>
        )}
        {fixtures?.kind === "loaded" && fixtures.data.items.length === 0 && (
          <p className="state-panel">No fixture sets available.</p>
        )}
        {createError !== null && (
          <div role="alert" className="state-panel state-panel-error">
            <h3>Could not create diff</h3>
            <p>{createError.message}</p>
            {createError.code !== null && (
              <p className="muted">
                Error code: <code>{createError.code}</code>
              </p>
            )}
          </div>
        )}
      </section>

      <section aria-labelledby="recent-diffs-heading" className="detail-card">
        <h2 id="recent-diffs-heading">Recent diffs</h2>
        {diffs === null && (
          <p role="status" className="state-panel">
            Loading diffs…
          </p>
        )}
        {diffs?.kind === "error" && (
          <div role="alert" className="state-panel state-panel-error">
            <h3>Could not load diffs</h3>
            <p>{diffs.error.message}</p>
            <p className="muted">
              Error code: <code>{diffs.error.code}</code>
            </p>
            <button
              type="button"
              className="button button-primary"
              onClick={() => setDiffsReload((token) => token + 1)}
            >
              Retry diffs
            </button>
          </div>
        )}
        {diffs?.kind === "loaded" && diffs.data.items.length === 0 && (
          <p className="state-panel">
            No diffs yet. Pick two versions and a fixture set to start a comparison.
          </p>
        )}
        {diffs?.kind === "loaded" && diffs.data.items.length > 0 && (
          <div className="table-wrap">
            <table className="data-table">
              <caption>Recent diffs</caption>
              <thead>
                <tr>
                  <th scope="col">Status</th>
                  <th scope="col">Diff</th>
                  <th scope="col">Base</th>
                  <th scope="col">Candidate</th>
                  <th scope="col">Fixture set</th>
                  <th scope="col">Created</th>
                  <th scope="col">Error</th>
                </tr>
              </thead>
              <tbody>
                {diffs.data.items.map((diff) => (
                  <tr key={diff.id}>
                    <td>
                      <StatusBadge status={diff.status} />
                    </td>
                    <td className="mono">
                      <Link to={`/diffs/${encodeURIComponent(diff.id)}`}>{diff.id}</Link>
                    </td>
                    <td>{versionLabel(diff.base_version_id)}</td>
                    <td>{versionLabel(diff.candidate_version_id)}</td>
                    <td>{fixtureSetLabel(diff.fixture_set_id)}</td>
                    <td className="nowrap">
                      <time dateTime={diff.created_at}>
                        {formatTimestamp(diff.created_at)}
                      </time>
                    </td>
                    <td>{diff.error_code === null ? "—" : <code>{diff.error_code}</code>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </section>
  );
}
