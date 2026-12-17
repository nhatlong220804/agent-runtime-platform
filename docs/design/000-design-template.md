# Design Doc Template

> Copy to `docs/design/NNN-<topic>.md`. Keep it 2-4 pages. Delete this note.
> Status: draft | accepted | implemented | superseded

| Field | Value |
|---|---|
| Author | Nguyen Hong Nhat Long |
| Date | YYYY-MM-DD |
| Status | draft |
| Milestone | M1 / M2 / ... |
| Related ADRs | docs/adr/NNN-*.md |
| Measured results | reports/*.md (or "not measured yet") |

## 1. Problem and why now

Two or three sentences. Who is harmed today, what it costs, why this is the next thing
to build rather than something else.

## 2. Goals / non-goals

- Goal:
- Goal:
- Non-goal (explicitly out of scope):
- Non-goal:

## 3. Constraints (hard numbers)

| Constraint | Value | Source |
|---|---|---|
| Time box | | |
| Budget | | |
| Latency target | | |
| Data volume | | |
| Team size | | |

## 4. Options considered

| Option | How it works | Why rejected / chosen | Evidence |
|---|---|---|---|
| A | | | |
| B | | | |
| **Chosen** | | | |

## 5. Design

### 5.1 Components

Map of boxes and arrows, one line per box: what it owns.

### 5.2 Interfaces

Exact schema or signature for every boundary. Not prose.

```text
POST /example
Request:  { ... }
Response: { ... }
Errors:   400 ... | 422 ... | 503 ...
```

### 5.3 Data contract

Fields, types, nullability, example record, validation rules.

### 5.4 Failure modes

| Failure | Detected by | System behavior | User sees | Alert |
|---|---|---|---|---|
| | | | | |

## 6. Rollout and rollback

How this ships, in steps, and the one command or one action that undoes it.

## 7. How we will know it works

| Metric | Definition | Measured on | Threshold | Where recorded |
|---|---|---|---|---|
| | | | | |

## 8. Risks

| Risk | Likelihood | Impact | Mitigation | Early signal |
|---|---|---|---|---|
| | | | | |

## 9. Open questions

- [ ] Question - who can answer it, by when.

## 10. Spec vs reality (fill after implementation)

| Spec said | Reality was | Change made | ADR |
|---|---|---|---|
| | | | |
