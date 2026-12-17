#!/usr/bin/env python3
"""Deterministic synthetic workspace generator for the M2 snapshot/restore benchmark.

Creates a tree with many small files plus an explicit larger-file sample and a target
duplicate-content ratio. Content, names and sizes depend only on (files, dupes, seed).
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
from pathlib import Path

# Distribution over unique canonical contents: (name, weight, min_bytes, max_bytes).
SIZE_CLASSES = [
    ("small", 0.85, 64, 512),
    ("medium", 0.12, 1024, 8192),
    ("large", 0.025, 16_384, 65_536),
    ("xlarge", 0.005, 262_144, 524_288),
]


def _pick_size(rng: random.Random) -> int:
    threshold = rng.random()
    cumulative = 0.0
    for _name, weight, lo, hi in SIZE_CLASSES:
        cumulative += weight
        if threshold <= cumulative:
            return rng.randint(lo, hi)
    _name, _weight, lo, hi = SIZE_CLASSES[-1]
    return rng.randint(lo, hi)


def _content_bytes(seed: int, canonical_index: int, size: int) -> bytes:
    content_seed = (seed * 1_000_003 + canonical_index * 97_409) & 0xFFFFFFFF
    rng = random.Random(content_seed)
    return rng.randbytes(size)


def generate_dataset(
    out_dir: str | Path,
    *,
    files: int = 500,
    dupes: float = 0.0,
    seed: int = 42,
    overwrite: bool = False,
) -> dict:
    if files < 1:
        raise ValueError("files must be >= 1")
    if not (0.0 <= dupes < 1.0):
        raise ValueError("dupes must be in [0, 1)")
    out = Path(out_dir)
    if out.exists():
        if not overwrite:
            raise FileExistsError(f"dataset directory already exists: {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True)

    unique_files = max(1, round(files * (1.0 - dupes)))
    unique_files = min(unique_files, files)
    duplicate_files = files - unique_files

    # Assign every canonical index a deterministic size class, then generate duplicates by
    # reusing a canonical index's content. Names are deterministic for the logical index.
    class_rng = random.Random(seed)
    canonical_sizes = [_pick_size(class_rng) for _ in range(unique_files)]
    canonical_class = []
    for size in canonical_sizes:
        canonical_class.append(
            next(name for name, _w, lo, hi in SIZE_CLASSES if lo <= size <= hi)
        )
    dup_rng = random.Random(seed ^ 0xD00D)
    duplicate_targets = [dup_rng.randrange(unique_files) for _ in range(duplicate_files)]

    dirs = max(1, min(64, max(4, files // 250)))
    logical_bytes = 0
    logical_class_counts = {name: 0 for name, *_ in SIZE_CLASSES}
    canonical_bytes = 0
    canonical_written: set[int] = set()

    for i in range(files):
        if i < unique_files:
            canonical = i
        else:
            canonical = duplicate_targets[i - unique_files]
        size = canonical_sizes[canonical]
        data = _content_bytes(seed, canonical, size)
        rel = Path(f"d{i % dirs:02d}") / f"s{(i // dirs) % 4}" / f"file-{i:06d}.bin"
        target = out / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        logical_bytes += size
        logical_class_counts[canonical_class[canonical]] += 1
        if canonical not in canonical_written:
            canonical_written.add(canonical)
            canonical_bytes += size

    unique_blobs = unique_files
    actual_dedup = round(1 - unique_blobs / files, 6)
    return {
        "files": files,
        "dirs": dirs * 4,
        "total_bytes": logical_bytes,
        "unique_blobs": unique_blobs,
        "unique_bytes": canonical_bytes,
        "dedup_ratio": actual_dedup,
        "dupes_target": dupes,
        "seed": seed,
        "size_classes": [
            {
                "name": name,
                "weight": weight,
                "min_bytes": lo,
                "max_bytes": hi,
                "file_count": logical_class_counts[name],
            }
            for name, weight, lo, hi in SIZE_CLASSES
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--files", type=int, default=500)
    parser.add_argument("--dupes", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    stats = generate_dataset(
        args.out,
        files=args.files,
        dupes=args.dupes,
        seed=args.seed,
        overwrite=args.overwrite,
    )
    stats["out"] = str(Path(args.out))
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
