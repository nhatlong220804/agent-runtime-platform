#!/usr/bin/env python3
"""Profile the M2 workspace snapshot/restore path with cProfile or as a py-spy target.

Generates/uses a deterministic dataset; for `snapshot` it starts from an empty store; for
`restore` it ensures a manifest exists (snapshot preparation is outside the profiled region when
--cprofile-out is given), then removes the destination and restores. cProfile only wraps the
selected operation and writes PROFILE + PROFILE.txt (top cumulative/tottime).
"""

from __future__ import annotations

import argparse
import cProfile
import json
import pstats
import shutil
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
REPO_ROOT = SCRIPT_DIR.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from gen_workspace import generate_dataset  # noqa: E402

from agent_platform.workspace import restore_workspace, snapshot_workspace  # noqa: E402
from agent_platform.workspace.blobs import BlobStore  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--operation", choices=["snapshot", "restore"], required=True)
    parser.add_argument("--source", help="existing dataset directory")
    parser.add_argument("--files", type=int, default=5000)
    parser.add_argument("--dupes", type=float, default=0.3)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--dataset-dir", default=None)
    parser.add_argument("--store-dir", default=None)
    parser.add_argument("--dest", default=None)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--incremental", action="store_true")
    parser.add_argument("--run-id", default="profile-run")
    parser.add_argument("--cprofile-out", default=None)
    args = parser.parse_args(argv)

    if args.source:
        dataset_dir = Path(args.source)
    else:
        dataset_dir = Path(
            args.dataset_dir
            or REPO_ROOT / "reports" / "local" / f"profile-ds-{args.files}-{args.dupes}-{args.seed}"
        )
        if dataset_dir.exists():
            shutil.rmtree(dataset_dir)
        generate_dataset(
            dataset_dir,
            files=args.files,
            dupes=args.dupes,
            seed=args.seed,
            overwrite=True,
        )
    if args.store_dir:
        store_dir = Path(args.store_dir)
        work_root = store_dir.parent
    else:
        work_root = dataset_dir.parent / f".profile-{dataset_dir.name}"
        store_dir = work_root / "store"
    dest = Path(args.dest) if args.dest else work_root / "restored"
    created_at = "2026-12-20T00:00:00Z"
    manifest = None

    if args.operation == "snapshot":
        shutil.rmtree(store_dir, ignore_errors=True)
        shutil.rmtree(dest, ignore_errors=True)
        store = BlobStore(store_dir)

        def target():
            return snapshot_workspace(
                dataset_dir,
                store,
                run_id=args.run_id,
                attempt=1,
                created_at=created_at,
                jobs=args.jobs,
                incremental=args.incremental,
            )
    else:
        store = BlobStore(store_dir)
        try:
            manifest = store.load_manifest(args.run_id, 1)
        except Exception:
            snapshot_workspace(
                dataset_dir,
                store,
                run_id=args.run_id,
                attempt=1,
                created_at=created_at,
                jobs=1,
                incremental=False,
            )
            manifest = store.load_manifest(args.run_id, 1)
        shutil.rmtree(dest, ignore_errors=True)

        def target():
            restore_workspace(manifest, store, dest, jobs=args.jobs)

    profiler = None
    if args.cprofile_out:
        profiler = cProfile.Profile()
        profiler.enable()
    started = time.perf_counter()
    result = target()
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if profiler is not None:
        profiler.disable()
        out = Path(args.cprofile_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        profiler.dump_stats(str(out))
        text_path = out.with_suffix(out.suffix + ".txt")
        with text_path.open("w", encoding="utf-8") as handle:
            stats = pstats.Stats(profiler, stream=handle).strip_dirs().sort_stats("cumulative")
            stats.print_stats(40)
            stats.sort_stats("tottime").print_stats(30)
        print(f"cprofile stats: {text_path}", file=sys.stderr)
    summary = {
        "operation": args.operation,
        "files": args.files,
        "dupes": args.dupes,
        "seed": args.seed,
        "jobs": args.jobs,
        "incremental": args.incremental,
        "elapsed_ms": round(elapsed_ms, 3),
        "store_dir": str(store_dir),
        "dest": str(dest),
    }
    if args.operation == "snapshot":
        summary["stats"] = result.stats.to_dict()
    elif manifest is not None:
        summary["stats"] = manifest.stats.to_dict()
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
