# sandbox_security

| Field | Value |
|---|---|
| Milestone | M2 |
| Status | not started |
| Question | Are isolation controls and path/integrity invariants verified? |
| Design | see docs/milestones/M2-*.md |
| Template | [docs/REPORT_TEMPLATE.md](../docs/REPORT_TEMPLATE.md) |

> Not started. No numbers exist yet — this file is a placeholder so the evidence index has a real
> target for the M2 gate. Do not cite this report until its Status is `complete`.

## What this report must contain

- `docker inspect` assertions for every control: non-root uid, cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs workspace, pids/mem/cpu/wall limits, network none
- Evidence the Docker socket is never exposed to agent containers (privileged boundary documented in ADR 003)
- Path safety: traversal, absolute paths, symlink escape, malformed manifest -> rejected with zero writes outside dest
- Corrupt/missing blob fails closed; partial snapshot never reports success
- Exit code / timeout (SIGTERM->grace->SIGKILL) / OOM / image-missing mapping to M1 lifecycle, one terminal event each
- Output cap truncation; concurrent snapshot/restore of identical blobs safe

## Gate checklist (from milestone doc)

- [ ] chosen isolation mechanism documented with privileged-boundary trade-offs
- [ ] real runner outputs map correctly to run status and logs
- [ ] security and integrity tests pass
- [ ] M1 integration still passes with the real runner

## Measured

_not started_

## Worse than expected

_not started_

## Decision

_not started_

## Next

_not started_

## Limitations

This report does not establish anything until it is complete.
