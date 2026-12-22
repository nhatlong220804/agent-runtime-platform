# Observability and Evidence Standard

## Run event contract

All significant run transitions emit one structured event with:

- `run_id`, monotonic `seq`, UTC `ts`, and `type`;
- `attempt`, status `from`/`to` where relevant;
- stable `code` for failure/retry/cancellation;
- a safe message and small structured details;
- optional correlated queue job ID later in M3.

Do not treat free-form logs as the authoritative event history. Console status and detail views
are derived from saved runs and events.

## Event taxonomy (initial)

`run.created`, `run.queued`, `run.started`, `run.heartbeat`, `run.retry_scheduled`,
`run.succeeded`, `run.failed`, `run.timed_out`, `run.cancel_requested`, `run.cancelled`,
`run.recovered`, `approval.requested` (M4-T08; tool call requires approval), `run.resumed`
(M4-T10; approved blocked run re-entered at the same attempt token), and later `tool.requested`,
`tool.decided`.
`run.heartbeat` is a reserved taxonomy type in M3: heartbeats update `heartbeat_at` and
`lease_expires_at` rather than appending an event row (avoiding a write every 5 s per run).

Terminal events are `run.succeeded`, `run.failed`, `run.timed_out`, and `run.cancelled`.
Each terminal event must be idempotent per run attempt/state transition.

## Metrics introduced in M3

- run counts by status and error class;
- run duration and queue wait percentiles;
- attempts and retries per run;
- stale run recoveries and oldest queued age;
- API request latency/error rate;
- worker heartbeat age and in-progress count.

## Required report format

Every milestone report answers:

1. **Measured:** exact metric, number, environment, and reproduction command.
2. **Worse than expected:** unexpected behavior, target miss, or unverified dependency.
3. **Decision:** accepted trade-off or changed implementation, with ADR link if applicable.
4. **Next:** up to three concrete actions.

A report with no measurements yet is labeled `in progress`, not passed.

## Proof inventory

| Claim | Artifact |
|---|---|
| API and state transitions | pytest output, `tests/`, `reports/m1-verification.md` |
| Real service integration | integration CI log, database/queue test names |
| Snapshot speedup | raw JSON, benchmark report, profile output |
| Load and recovery | load/chaos scripts and measured reports |
| Policy and approval safety | adversarial matrix, audit samples |
| Version comparison | persisted diff and golden-set provenance |
| Deployment/rollback | clean-start log, runbook, rollback drill |

## Evidence checklist

Before adding a claim to the README:

- a reviewer can identify the exact public behavior;
- a reviewer can run the main check with one documented command;
- numbers are not copied without their test environment;
- limitations are visible in the README and report;
- the design explains one difficult trade-off rather than only listing technologies.
