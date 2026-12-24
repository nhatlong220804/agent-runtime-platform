"""Operational verification for a workspace manifest and its content-addressed blob store.

Usage:
    python -m agent_platform.workspace.verify --manifest PATH --store DIR

Prints ``ok entries=<n> blobs=<n> logical_bytes=<n> unique_bytes=<n>`` and exits 0 when
every file entry's blob exists, matches its recorded size and SHA-256; otherwise prints a
``corrupt:``/``invalid:`` message and exits 1. Symlinks/directories carry no blob and are
counted but not hashed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from agent_platform.workspace.blobs import BlobStore, BlobStoreError
from agent_platform.workspace.manifest import Manifest, ManifestError


def verify_manifest(manifest_path: Path, store_dir: Path) -> dict[str, int]:
    """Verify every file entry; raises ManifestError/BlobStoreError on the first failure."""
    manifest = Manifest.from_bytes(manifest_path.read_bytes())
    store = BlobStore(store_dir)
    unique: dict[str, int] = {}
    logical_bytes = 0
    for entry in manifest.entries:
        if entry.type != "file":
            continue
        assert entry.sha256 is not None and entry.size is not None
        if entry.sha256 not in unique:
            store.verify(entry.sha256, entry.size)
            unique[entry.sha256] = entry.size
        logical_bytes += entry.size
    return {
        "entries": len(manifest.entries),
        "blobs": len(unique),
        "logical_bytes": logical_bytes,
        "unique_bytes": sum(unique.values()),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--store", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        stats = verify_manifest(args.manifest, args.store)
    except (OSError, ManifestError, BlobStoreError, ValueError) as exc:
        print(f"corrupt: {exc}", file=sys.stderr)
        return 1
    print(
        "ok entries={entries} blobs={blobs} logical_bytes={logical_bytes} "
        "unique_bytes={unique_bytes}".format(**stats)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
