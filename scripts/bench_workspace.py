#!/usr/bin/env python3
"""Benchmark harness for M2 workspace snapshot/restore candidates.

Methods: naive copy, tar archive, content-addressed dedup sequential, dedup parallel,
incremental/warm second snapshot. Every restore is verified byte-equivalent to the source
(timings are separate from verification). Raw JSON is written for reports.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import shutil
import statistics
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from gen_workspace import generate_dataset  # noqa: E402

REPO_ROOT = SCRIPT_DIR.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent_platform.workspace import restore_workspace, snapshot_workspace  # noqa: E402
from agent_platform.workspace.blobs import BlobStore  # noqa: E402

ALL_METHODS = ["copy", "tar", "dedup_seq", "dedup_parallel", "incremental_warm"]


def tree_fingerprint(root: Path) -> dict[str, tuple]:
    result: dict[str, tuple] = {}
    for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[rel] = ("symlink", os.readlink(path))
        elif path.is_dir():
            result[rel] = ("dir", None, None)
        else:
            digest = hashlib.sha256()
            size = 0
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(1024 * 1024)
                    if not chunk:
                        break
                    digest.update(chunk)
                    size += len(chunk)
            result[rel] = ("file", size, digest.hexdigest())
    return result


def dir_bytes(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            total += path.stat().st_size
    return total


def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (len(ordered) - 1) * p
    lower = math.floor(rank)
    upper = math.ceil(rank)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (rank - lower)


def timed(func):
    started = time.perf_counter()
    value = func()
    return (time.perf_counter() - started) * 1000.0, value


class Runner:
    def __init__(self, source: Path, work_root: Path, *, jobs: int, tar_bin: str) -> None:
        self.source = source
        self.work_root = work_root
        self.jobs = jobs
        self.tar_bin = tar_bin
        self.attempt_counter = 0

    def cleanup_work(self) -> None:
        for name in ("copy", "tar", "dedup_seq", "dedup_parallel", "incremental_warm"):
            target = self.work_root / name
            if target.exists():
                shutil.rmtree(target)
        warm_restore = self.work_root / ".incremental-restore"
        if warm_restore.exists():
            shutil.rmtree(warm_restore)

    def prepare_warm_store(self) -> BlobStore:
        store_path = self.work_root / "incremental-warm-store"
        store = BlobStore(store_path)
        if not (store_path / "manifests").exists() or not any(
            (store_path / "blobs").rglob("*")
        ):
            snapshot_workspace(
                self.source,
                store,
                run_id="bench-warm",
                attempt=1,
                created_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            )
        return store

    def run_method(self, method: str, tag: str) -> dict:
        now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        work = self.work_root / method / tag
        if work.exists():
            shutil.rmtree(work)
        work.mkdir(parents=True, exist_ok=True)
        dest = work / "restored"
        stored_bytes = 0
        restore_fn = None
        snapshot_fn = None

        if method == "copy":
            snap = work / "snap"

            def snapshot_fn():
                shutil.copytree(self.source, snap)

            def restore_fn():
                shutil.copytree(snap, dest)

        elif method == "tar":
            archive = work / "snap.tar"

            def snapshot_fn():
                subprocess.run(
                    [self.tar_bin, "-cf", str(archive), "-C", str(self.source), "."],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )

            def restore_fn():
                dest.mkdir(parents=True)
                subprocess.run(
                    [self.tar_bin, "-xf", str(archive), "-C", str(dest)],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )

            # Stored bytes are measured after snapshot, outside timing.
        elif method in ("dedup_seq", "dedup_parallel", "incremental_warm"):
            jobs = self.jobs if method == "dedup_parallel" else 1
            if method == "incremental_warm":
                store = self.work_root / "incremental-warm-store"
                blob_store = BlobStore(store)
                self.attempt_counter += 1
                attempt = self.attempt_counter

                def snapshot_with_manifest():
                    manifest = snapshot_workspace(
                        self.source,
                        blob_store,
                        run_id="bench-warm",
                        attempt=attempt,
                        created_at=now,
                        jobs=jobs,
                        incremental=True,
                    )
                    manifest_box["manifest"] = manifest
                    return manifest

                snapshot_fn = snapshot_with_manifest
                stored_bytes = None  # warm snapshot reuses the prepared store
            else:
                blob_store = BlobStore(work / "store")

                def snapshot_with_manifest():
                    manifest = snapshot_workspace(
                        self.source,
                        blob_store,
                        run_id=f"bench-{method}-{tag}",
                        attempt=1,
                        created_at=now,
                        jobs=jobs,
                        incremental=False,
                    )
                    manifest_box["manifest"] = manifest
                    return manifest

                snapshot_fn = snapshot_with_manifest

            manifest_box: dict = {}

            def restore_from_manifest():
                restore_workspace(manifest_box["manifest"], blob_store, dest, jobs=jobs)

            restore_fn = restore_from_manifest
        else:
            raise ValueError(f"unknown method: {method}")

        snapshot_ms, _ = timed(snapshot_fn)
        if method == "copy":
            snapshot_tree = work / "snap"
            stored_bytes = (
                dir_bytes(snapshot_tree) if snapshot_tree.exists() else 0
            )
        elif method == "tar":
            stored_bytes = (work / "snap.tar").stat().st_size
        elif method != "incremental_warm":
            snapshot_store = work / "store" / "blobs"
            stored_bytes = dir_bytes(snapshot_store) if snapshot_store.exists() else 0

        restore_ms, _ = timed(restore_fn)
        # reset snapshot timer didn't include verification; verify now outside timings.
        return {
            "snapshot_ms": round(snapshot_ms, 3),
            "restore_ms": round(restore_ms, 3),
            "stored_bytes": stored_bytes,
            "work": work,
            "dest": dest,
        }


def summarize(values: list[float]) -> dict:
    return {
        "n": len(values),
        "p50": round(percentile(values, 0.5), 3),
        "p95": round(percentile(values, 0.95), 3),
        "min": round(min(values), 3),
        "max": round(max(values), 3),
        "median": round(statistics.median(values), 3),
    }


def environment() -> dict:
    return {
        "hostname": os.environ.get("COMPUTERNAME") or os.uname().nodename,
        "platform": os.name,
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "filesystem": "see reports/m2-environment.md",
    }


def run_benchmark(args) -> dict:
    started = time.perf_counter()
    source = Path(args.source) if args.source else None
    dataset_stats: dict
    if source is None:
        dataset_dir = Path(
            args.dataset_dir
            or REPO_ROOT / "reports" / "local" / f"dataset-{args.files}-{args.dupes}-{args.seed}"
        )
        dataset_stats = generate_dataset(
            dataset_dir,
            files=args.files,
            dupes=args.dupes,
            seed=args.seed,
            overwrite=args.overwrite_dataset,
        )
        dataset_stats["path"] = str(dataset_dir)
        source = dataset_dir
    else:
        file_count = sum(1 for p in source.rglob("*") if p.is_file())
        dataset_stats = {"path": str(source), "files": file_count}
    if not source.is_dir():
        raise FileNotFoundError(f"dataset source does not exist: {source}")

    if args.repetitions < 1:
        raise ValueError("repetitions must be >= 1")
    warmup_rounds = getattr(args, "warmup", 1)
    if warmup_rounds < 0:
        raise ValueError("warmup must be >= 0")
    verify_cadence = getattr(args, "verify", "every")
    if verify_cadence not in ("every", "first"):
        raise ValueError("verify must be 'every' or 'first'")
    methods = [m.strip() for m in args.methods.split(",") if m.strip()]
    unknown = [m for m in methods if m not in ALL_METHODS]
    if unknown:
        raise ValueError(f"unknown methods: {unknown}")

    tar_bin = shutil.which("tar") or "tar"
    if args.work_dir:
        work_root = Path(args.work_dir)
    else:
        work_root = source.parent / f".bench-work-{source.name}"
    if work_root.exists():
        shutil.rmtree(work_root)
    work_root.mkdir(parents=True)

    rng = random.Random(args.order_seed)
    src_fp = tree_fingerprint(source)
    file_entries = [info for info in src_fp.values() if info[0] == "file"]
    unique_by_hash: dict[str, int] = {}
    for _kind, size, digest in file_entries:
        unique_by_hash[digest] = size
    dataset_stats.update(
        {
            "files": len(file_entries),
            "total_bytes": sum(info[1] for info in file_entries),
            "unique_blobs": len(unique_by_hash),
            "unique_bytes": sum(unique_by_hash.values()),
            "dedup_ratio": (
                round(1 - len(unique_by_hash) / len(file_entries), 6)
                if file_entries
                else 0.0
            ),
        }
    )
    dataset_stats.setdefault("dupes_target", args.dupes)
    dataset_stats.setdefault("seed", args.seed)
    if "size_classes" not in dataset_stats:
        dataset_stats["size_classes"] = (
            "generator default distribution (see reports/snapshot_benchmark.md); "
            "not re-derived when reusing --source"
        )

    # Incremental/warm needs a pre-populated store before its warm-up round.
    li = None
    if "incremental_warm" in methods:
        li = Runner(source, work_root, jobs=args.jobs, tar_bin=tar_bin)
        li.prepare_warm_store()
        # attempt 1 already used to populate the warm store; timed snapshots start at attempt 2
        li.attempt_counter = 1

    results: dict[str, dict] = {
        m: {"snapshot_ms": [], "restore_ms": [], "stored_bytes": [], "verified_reps": 0}
        for m in methods
    }
    phases = [f"warmup-{i}" for i in range(warmup_rounds)] + [
        f"rep{r}" for r in range(args.repetitions)
    ]
    verified = True
    verified_reps_count = 0
    for phase in phases:
        order = methods[:]
        rng.shuffle(order)
        for method in order:
            if method == "incremental_warm":
                runner = li
            else:
                runner = Runner(source, work_root, jobs=args.jobs, tar_bin=tar_bin)
                runner.cleanup_work()
            record = runner.run_method(method, phase)
            should_verify = (
                verify_cadence == "every"
                or phase.startswith("warmup")
                or phase == "rep0"
            )
            if should_verify:
                if tree_fingerprint(record["dest"]) != src_fp:
                    verified = False
                    raise RuntimeError(
                        f"restore verification failed for method={method} phase={phase}"
                    )
                verified_reps_count += 1
            if not phase.startswith("warmup"):
                results[method]["snapshot_ms"].append(record["snapshot_ms"])
                results[method]["restore_ms"].append(record["restore_ms"])
                results[method]["stored_bytes"].append(record["stored_bytes"])
                if should_verify:
                    results[method]["verified_reps"] += 1
            # Clean per-rep work unless it is the warm store or warm store itself.
            if method == "incremental_warm":
                if record["dest"].exists():
                    shutil.rmtree(record["dest"], ignore_errors=True)
                shutil.rmtree(record["work"], ignore_errors=True)
            elif method == "tar" or method == "copy" or method.startswith("dedup"):
                shutil.rmtree(record["work"], ignore_errors=True)

    summary = {}
    for method in methods:
        entry = results[method]
        snap = entry["snapshot_ms"]
        rest = entry["restore_ms"]
        stored = [b for b in entry["stored_bytes"] if b is not None]
        summary[method] = {
            "snapshot": summarize(snap),
            "restore": summarize(rest),
            "snapshot_ms": snap,
            "restore_ms": rest,
            "stored_bytes": max(stored) if stored else None,
            "verified_reps": entry["verified_reps"],
        }

    raw = {
        "harness": "scripts/bench_workspace.py",
        "started_at": datetime.now(UTC).isoformat(),
        "duration_s": round(time.perf_counter() - started, 3),
        "argument": {
            "source": str(source),
            "files": args.files,
            "dupes": args.dupes,
            "seed": args.seed,
            "repetitions": args.repetitions,
            "warmup": warmup_rounds,
            "jobs": args.jobs,
            "methods": methods,
            "order_seed": args.order_seed,
            "tar_bin": tar_bin,
            "verify": verify_cadence,
        },
        "protocol_warning": (
            None
            if args.repetitions >= 5 and warmup_rounds >= 1 and verify_cadence == "every"
            else "not the full M2 protocol (requires >=5 reps, warm-up>=1, verify=every)"
        ),
        "environment": environment(),
        "dataset": dataset_stats,
        "cache_state": {
            "store_state": (
                "cold store per snapshot repetition for copy/tar/dedup; "
                "warm store for incremental_warm"
            ),
            "os_page_cache": (
                "warm after dataset generation and method warm-up "
                "(not cold-cache benchmark)"
            ),
        },
        "percentile_definition": "linear interpolation; p50=median; p95=0.95 rank",
        "verification": {
            "all_restores_byte_equivalent": verified,
            "verify_cadence": verify_cadence,
            "verified_restores": verified_reps_count,
            "verified_timed_reps_per_method": {
                m: results[m]["verified_reps"] for m in methods
            },
            "source_fingerprint_entries": len(src_fp),
        },
        "methods": summary,
        "failed_or_excluded": [
            {
                "method": "packing",
                "reason": "not implemented before profiling; decide after M2-T11 profile evidence",
            }
        ],
    }
    if not args.keep_work:
        shutil.rmtree(work_root, ignore_errors=True)
    return raw


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="existing dataset directory (skip generation)")
    parser.add_argument("--files", type=int, default=500)
    parser.add_argument("--dupes", type=float, default=0.0)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--dataset-dir", default=None)
    parser.add_argument("--overwrite-dataset", action="store_true")
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--verify", choices=["every", "first"], default="every")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--methods", default=",".join(ALL_METHODS))
    parser.add_argument("--out", default="reports/local/bench_workspace.json")
    parser.add_argument("--order-seed", type=int, default=7)
    parser.add_argument("--work-dir", default=None)
    parser.add_argument("--keep-work", action="store_true")
    args = parser.parse_args(argv)
    raw = run_benchmark(args)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(raw, indent=2, default=str), encoding="utf-8")
    print(
        json.dumps(
            {
                "out": str(out),
                "methods": list(raw["methods"]),
                "duration_s": raw["duration_s"],
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
