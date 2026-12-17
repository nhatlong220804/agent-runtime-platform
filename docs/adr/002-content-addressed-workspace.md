# ADR 002 — Content-Addressed Workspace Snapshots

| Field | Value |
|---|---|
| Status | proposed (manifest v1 + blob store + fail-closed restore + fixture/property suite implemented in M2-T06..T08; optimization, benchmark and acceptance pending) |
| Date | 2026-12-17 |
| Deciders | Nguyen Hong Nhat Long |
| Related design doc | docs/design/002-sandbox-workspace.md |

## Context

An agent's working files must survive a worker crash and move between workers. Workspace
save/restore must be fast on tens of thousands of files, supported by profiling and benchmark
evidence rather than intuition. Correctness comes first: restore must be byte-identical, paths
must not escape the workspace, and a corrupt manifest or blob must fail closed.

Baselines required by the milestone: naive filesystem copy and tar. We need a representation
that makes deduplication, integrity checking and incremental restore natural rather than bolted
on.

## Options

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Naive directory copy | trivial, fast for large sequential files | no dedup, no integrity, partial copies on crash | baseline only |
| tar archive | one file, portable, second baseline | no random access, no dedup, restore rewrites everything | baseline only |
| Content-addressed blob store + JSON manifest (chosen) | dedup by content; integrity = hash; incremental = blob presence + manifest diff; inspectable | hash CPU cost; many small blobs = many files/inodes; manifest must be deterministic | chosen |
| RocksDB / SQLite blob store | single file store, less inode pressure | new dependency, opaque, harder to inspect in a review | rejected unless packing benchmark shows a real problem |
| Overlay/rsync-style incremental | efficient warm restore | host-specific, less portable across worker machines | not in M2 |
| Object storage (S3/MinIO) | remote sharing | new service without a demonstrated failure; out of scope | rejected |

## Decision

Use a content-addressed store:

- blob key = SHA-256 of exact file content, stored at `blobs/sha256/<first2>/<full64>`;
- a versioned, deterministic JSON manifest lists sorted entries (`path`, `type`, `size`, `mode`,
  `sha256` or symlink `target`) plus stats;
- writes are temp-file + `os.replace`; restores verify size and hash on read and after write;
- paths are relative, normalised, no `..`/absolute segments; symlinks that resolve outside the
  root are rejected at snapshot and restore;
- naive copy and tar remain the benchmark baselines. Dedup, parallel transfer, optional packing
  and incremental restore are compared one variable at a time, and any workload where the chosen
  method loses is reported.

## Consequences

- Positive: dedup ratio is a data property; incremental snapshot is cheap when blobs already exist;
  integrity checks are a single hash comparison; the format is easy to inspect in a review.
- Negative (accepted trade-off): hashing large files costs CPU and can dominate on cold caches;
  small-file datasets create many store entries (a packing option is measured, not assumed).
- Negative: symlink semantics need explicit rules and tests; hardlinks are not represented.
- Harder later: remote transfer will want chunk-level or packed blobs; the manifest schema version
  gives room to add a packing mode.

## Revisit trigger

Reopen if the M2 benchmark shows hashing > 50% of snapshot time on the target distribution, or
if restore is slower than naive copy for a workload we care about. Revisit blob storage (packed
packs / SQLite) only if inode/metadata cost is the measured bottleneck.

## Spec vs reality

Not implemented yet. Fill after M2.
