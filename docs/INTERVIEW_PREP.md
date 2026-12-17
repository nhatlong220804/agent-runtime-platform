# Interview Preparation — Question Bank with Answer Outlines

Use these to rehearse out loud (60-90 s per answer) once the corresponding milestone has real
numbers. Answer outlines are short on purpose: they point at the design decision and the measured
evidence; they are not scripts to memorise word for word.

Asking a good follow-up or naming a limitation is a strength, not a weakness.

---

## M1 — Durable Run Foundation

**1. Why keep run state in PostgreSQL if Redis already stores queued jobs?**
Redis is the dispatch transport: it can lose state on restart and does not answer indexed
lifecycle queries or audit questions. PostgreSQL holds `runs` + `run_events` with guarded
transitions; Redis carries only the run UUID. A post-commit enqueue failure therefore leaves a
durable `queued` record (503 path), not a lost job or a false `running`.
Evidence: design 001 §Writer and transaction rules; ADR 001.

**2. What exactly does an idempotency key cover?**
Scope is (agent name, key, request fingerprint); the fingerprint is SHA-256 over canonical JSON
of agent name, version, input, timeout, max attempts. Same key + same body → 200 replay of the
original without re-enqueue; same key + different body → 409 `idempotency_conflict`.
Evidence: design 001 §API contract; tests create/replay.

**3. Which timeout applies to an inert runner versus a real blocking subprocess later?**
Same per-attempt `timeout_seconds` contract in the run row; M1's EchoRunner uses bounded
interruptible waits; M2's container runner maps a real wall-clock expiry to `timed_out` with
SIGTERM→grace→SIGKILL. Heartbeat and lease expiry are recovery concepts, not a timeout.
Evidence: design 001 §Runner and timing; design 002 §Failure modes.

**4. What does a version number (`row_version`) prevent that a status check alone does not?**
It is an optimistic concurrency guard: a stale writer holding an old version cannot overwrite a
newer state; the guarded update matches zero rows. Status alone allows two writers at the same
status to both "succeed".
Evidence: design 001 §Writer rules; M3 adds attempt_token for per-attempt fencing.

**5. Which crash scenarios remain untested until M3?**
Worker killed mid-run (stale lease, recovery), duplicate scheduler ticks, Redis restart with
queued runs, database outage/readiness, zombie worker writes. M1 only has a recovery primitive
and unit tests with a fake clock; the real recovery report is M3 chaos.
Evidence: M1 out-of-scope; M3 chaos.

**Common follow-up:** *"What is at-least-once?"* — An attempt may execute more than once after
crash/recovery; the platform's guarantee is one terminal state per attempt/run and a visible
recovery event, not exactly-once side effects.

---

## M2 — Sandbox and Workspace

**1. Why can hashing or parallel transfer be slower for some file distributions?**
Hashing is CPU-bound over every byte, so for large cold files or many tiny files metadata
(hashing + open/stat) can dominate while a plain copy streams in parallel. Parallel workers add
scheduler overhead and contention on small files. That is why the report includes workloads where
the chosen method loses, with the profile showing the hot function and its share.
Evidence: `reports/snapshot_benchmark.md`, cProfile/py-spy output.

**2. How do you benchmark cold cache without claiming more than the operating system permits?**
Report cold vs warm separately; record what we did (fresh copies, first run after setup, cache
state) and don't claim a true cold cache if the OS holds pages. Randomise method order, repeat
≥5, keep raw samples, state hardware/filesystem. Be explicit that public CI runners are noisy and
are not used for absolute numbers.
Evidence: benchmark protocol in M2 doc §7.

**3. What is trusted in a content hash and what still needs authorization?**
The hash proves the blob content matches the manifest; it does not say who may read that blob.
Cross-run access and workspace visibility are policy questions (M4). Paths and hashes do not
authorize by themselves. Restore also rejects escaping symlinks, absolute paths and malformed
manifests.
Evidence: design 002 §Data contract; M2 path tests.

**4. How do timeout, worker heartbeat and container termination interact?**
The worker owns the run and its lease; the sandbox returns facts (exit code, timed_out,
oom_killed). Timeout is enforced inside the runner with a wall clock and a SIGTERM→grace→SIGKILL
sequence; the worker maps the result to one terminal status. A heartbeat only extends the lease;
a lost lease means the worker must stop writing (fencing token).
Evidence: design 002 §Runner contract; M3 recovery.

**5. Why is Docker socket access itself a security boundary?**
The daemon socket is root-equivalent on the host — mounting it into a container lets that
container start privileged containers or mount host paths. Only the worker process holds it; no
agent-facing container ever sees it. The report lists the controls asserted from `docker inspect`
and says plainly that the socket is a privileged boundary.
Evidence: ADR 003, `reports/sandbox_security.md`.

---

## M3 — Triggers, Observability, Recovery

**1. Why can't exactly-once be promised from PostgreSQL + Redis alone?**
An external side effect and the database commit cannot be made atomic across processes: a crash
between "effect done" and "state committed" forces a retry that duplicates the effect, or a lost
effect if not retried. We document at-least-once dispatch, a single terminal state per attempt,
and fencing; side-effect reconciliation is the workload's concern (M4 ties approvals/budgets to
the attempt token).
Evidence: ADR 005.

**2. Why does heartbeating require fencing, not merely a stale timestamp?**
A timestamp tells you the worker has not checked in; it does not stop that worker from waking
up and writing a terminal state. Every claim mints an `attempt_token`; every write guards on it.
If the reaper moved on, the old worker's guarded update matches zero rows and emits nothing.
Evidence: M3-T07/T09 chaos zombie test.

**3. How does SSE reconnect without skipping or duplicating authoritative events?**
`run_events` is the authority, ordered by `(run_id, seq)`. SSE sends `id: <seq>`; a client
reconnecting with `Last-Event-ID: N` is replayed events with `seq > N` and then polled from the
DB. A disconnected client loses nothing; the history endpoint has the same contract.
Evidence: design 003 §SSE contract and tests.

**4. Which metrics diagnose queue backup versus slow agent execution?**
Queue wait = `started_at - created_at` histogram and `oldest_queued_age_seconds`; slow execution
= `run_duration_seconds` separate from queue wait, worker inflight count, heartbeat age. A backup
shows rising oldest-queued age with idle workers (workers down/Redis issue); slow execution
shows normal queue wait but long run duration.
Evidence: design 003 metrics list; `reports/load_test.md`.

**5. What would you do after three recoveries of the same poison run?**
It reaches `max_attempts` → terminal `failed` (`lease_expired` policy) and visible events. I
would check the recovery count and attempt events, confirm the run is now terminal (no infinite
stale loop), and alert: repeated recoveries indicate a poison workload or a worker crash pattern.
Evidence: recovery policy table; poison test.

---

## M4 — MCP Gateway, Policy, Budgets

**1. Why can a read-only SQL validator not be the only security control?**
A validator parses text and is easy to get subtly wrong (stacked statements, comments, literals).
Defence in depth: a second layer opens the database read-only (`mode=ro`), so the engine refuses
writes even if the validator misses something. The gateway treats the validator as one signal,
not the whole control.
Evidence: prior `mcp-sql-agent` guard tests; design 004 §Policy model.

**2. Why is MCP output untrusted even from an approved server?**
Approval says the server is allowed to be called, not that every byte it returns is safe: the
output can contain prompt injection text, stale data or secrets. The gateway validates the
envelope, truncates to the size cap, redacts, and the platform never turns tool data into policy or
approval instructions. A test uses a real `search_policy` output containing an injected
"ignore instructions" line and asserts no follow-on action.
Evidence: adversarial matrix; policy/approval binding.

**3. How does an approval bind to an attempt, and what occurs on retry?**
The approval row is keyed by `(run_id, attempt_token, tool_call_id)` with a one-time `used_at`
guard and expiry. Retrying a tool call under the same attempt/step replays the decision; a run
recovered onto a new `attempt_token` makes the old approval `stale` (409) — the call must be
requested and approved again. Approval resumes a `blocked` run via a job that re-enters the same
attempt at the persisted step cursor.
Evidence: design 004 §Approval binding; stale/replay tests.

**4. Where are cost limits enforced when usage is only known after a model response?**
Three places: pre-call checks against remaining per-run token/cost budget and input caps; a cap
on requested output tokens; post-call accounting that records actual usage and marks any overrun
(`overruns` counter) — unknown usage is `tokens_unknown=true`, never zero. Pricing is versioned
so the number reproduces.
Evidence: `reports/model_cost.md`.

**5. Which tool failures may be retried, and which must fail closed?**
Typed transient failures (server unavailable, timeout) follow the documented retry policy while
attempts remain. Policy-engine errors, schema-invalid arguments, approval violations, denied
tools, and SQL guard rejections are permanent denials for that call — fail closed, no automatic
retry.
Evidence: design 004 failure modes; adversarial matrix.

---

## M5 — Version Diff and Console

**1. Why is a paired fixture comparison more informative than comparing two global averages?**
Averages hide per-case flips: version B can look cheaper while failing ten hard questions.
Pairing by fixture shows exactly which cases changed outcome, which regressed, and which were
excluded, and the provenance records the same fixture set/config.
Evidence: design 005 §Diff rules.

**2. What invalidates a latency comparison between two versions?**
Different concurrency, timeout, environment or worker load; a version that times out more (its
timed-out cases are excluded, not counted as fast); cache/warm-up effects. If concurrency differs
the diff is marked `uncontrolled` and no latency regression is flagged.
Evidence: ADR 008.

**3. How do you handle a candidate that is cheaper because it answered fewer questions?**
Outcome class changes dominate: `new_failure`/`outcome_changed` are flagged and the summary shows
answered counts both sides (and exclusions); the diff isn't a single "improvement" number, and the
report explicitly calls this trade-off out.
Evidence: `test_diff_cheaper_but_worse_is_not_improvement`; `reports/version_diff.md`.

**4. Why must outcome `unknown` differ from failure?**
`unknown` means the outcome could not be derived (missing/invalid metric) — treating it as
failure or as success invents data. Unknown stays its own class, cost/tokens stay null and summary
counts `unknown_cost_n`; it never silently becomes a zero-cost success.
Evidence: outcome classes table; tests.

**5. Which regressions deserve an API warning versus a release-blocking gate?**
The API highlights `new_failure`, `outcome_changed`, latency and cost regressions for a reviewer.
A release-blocking gate should be reserved for deterministic checks (e.g., contract tests, a
chosen quality floor on paired counts) — not for a noisy single-case latency or a small-N judge
score; those stay warnings. This distinction is stated rather than hard-coded as a gate.
Evidence: design 005; diff report.

---

## M6 — Delivery, Operations, Release

**1. What stops a clean setup on a new machine today?**
Answer from `reports/clean_start.md`: list what was actually required (env file, Docker daemon,
pinned image digests, migration job, ports) and the timed fresh-run steps. Anything that needed
manual fixing is listed as fixed or as a known limitation, not hidden.
Evidence: clean_start timing and commands.

**2. Which migration could prevent rollback and how will you detect it?**
A migration that drops/renames a column or makes an irreversible data change cannot downgrade
safely. It is marked "forward recovery only" in the release notes with the exact commands; the
rollback drill uses the previous compatible image and confirms readiness/history. Detection: a
migration downgrade test fails or the release checklist flags it.
Evidence: `alembic downgrade` checks; release notes.

**3. Which alert indicates harm rather than mere resource utilisation?**
Harm signals: `runs_terminal_total{status="failed"}` spike with a matching error class,
oldest queued age rising while workers are idle, stale recoveries repeatedly for the same run,
policy `fail_closed` denials, readiness sustained false, any detected false-success terminal.
CPU/memory utilisation alone is a capacity signal, not harm.
Evidence: `docs/SLO.md` alert candidates.

**4. What remains unsuitable for real production and why?**
Single-host compose (not HA), dev-grade in-cluster Postgres/Redis in kind, at-least-once side
effects, static token/console auth, lab-scale load/chaos numbers, no multi-tenant isolation, no
long-term telemetry storage. README lists them; release notes say `not production-ready`.
Evidence: README limitations; M6 report.

**5. Which design decision changed most after measurement?**
Point to the design's `Spec vs reality` row with the biggest change (for example: the snapshot
method that won, a recovery/load assumption that missed target, or a metric label that had to be
dropped for cardinality) and name the measured signal that caused it.
Evidence: Spec-vs-reality tables across designs 001-006.

---

## Behavioural / STAR stories (3)

Prepare one per theme, 60-90 s each, with a number.

| Theme | Situation | Task | Action | Result |
|---|---|---|---|---|
| Ownership under ambiguity | HQSoft migration of MSSQL reports: data parity not obvious from "no error" | verify two databases match without manual spot-checks | designed four-layer check (schema, formula, logic, invariant) + PowerShell reconciliation; MCP workflows for stored-procedure refactor | ~65% turnaround cut across 15+ production reports |
| Debugging by measurement | (from this repo, once M2/M3 done) a benchmark or recovery result surprised expectations | find the bottleneck/cause before changing code | profiled (cProfile/py-spy) or raw timeline analysis, changed one variable, re-measured | report row with before/after and the workload where it does not help |
| Teaching / clarity | explaining a hard design decision to a non-specialist or in a review | make the trade-off legible without dumbing it down | wrote a design doc with rejected options + a failure table; a demo that shows one failure | reviewer can repeat the reasoning back; a documented limitation accepted by design |

**Questions to ask the interviewer:** what does a weekly release look like for this platform in
practice; which of the three intern projects is the closest fit to current team priorities; how
does the team decide when an agent/tool capability is safe enough to expose to other teams?
