#!/usr/bin/env python3
"""Run the full M2 benchmark matrix: sizes x duplicate ratios, raw JSON per combo.

Defaults: 20,000 and 50,000 files x duplicate ratios 0 / 0.3 / 0.7, seed 42,
5 timed repetitions after 1 warm-up round, all methods. Each combination is
generated deterministically (scripts/gen_workspace.py rules), benchmarked with
scripts/bench_workspace.py and written to <out-dir>/bench-<files>-dupes-<pct>.json.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import bench_workspace as bw  # noqa: E402
from gen_workspace import generate_dataset  # noqa: E402

REPO_ROOT = SCRIPT_DIR.parent


def _csv_ints(value: str) -> list[int]:
    return [int(part.strip()) for part in value.split(",") if part.strip()]


def _csv_floats(value: str) -> list[float]:
    return [float(part.strip()) for part in value.split(",") if part.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", default="20000,50000")
    parser.add_argument("--dupes", default="0,0.3,0.7")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--methods", default=",".join(bw.ALL_METHODS))
    parser.add_argument("--verify", choices=["every", "first"], default="every")
    parser.add_argument("--order-seed", type=int, default=7)
    parser.add_argument("--out-dir", default="reports/local/bench-matrix")
    parser.add_argument("--dataset-root", default="reports/local/datasets")
    parser.add_argument("--remove-datasets", action="store_true")
    parser.add_argument("--reuse-existing-dataset", action="store_true")
    args = parser.parse_args(argv)

    sizes = _csv_ints(args.sizes)
    dupes_list = _csv_floats(args.dupes)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dataset_root = Path(args.dataset_root)
    dataset_root.mkdir(parents=True, exist_ok=True)

    records = []
    for files in sizes:
        for dupes in dupes_list:
            pct = int(round(dupes * 100))
            tag = f"ds-{files}-dupes-{pct}"
            dataset_dir = dataset_root / tag
            if dataset_dir.exists() and not args.reuse_existing_dataset:
                shutil.rmtree(dataset_dir)
            if not dataset_dir.exists():
                generate_dataset(
                    dataset_dir,
                    files=files,
                    dupes=dupes,
                    seed=args.seed,
                    overwrite=True,
                )
            run_args = argparse.Namespace(
                source=str(dataset_dir),
                files=files,
                dupes=dupes,
                seed=args.seed,
                dataset_dir=str(dataset_dir),
                overwrite_dataset=False,
                repetitions=args.repetitions,
                warmup=args.warmup,
                verify=args.verify,
                jobs=args.jobs,
                methods=args.methods,
                out=str(out_dir / f"bench-{files}-dupes-{pct}.json"),
                order_seed=args.order_seed,
                work_dir=None,
                keep_work=False,
            )
            raw = bw.run_benchmark(run_args)
            out_path = Path(run_args.out)
            out_path.write_text(json.dumps(raw, indent=2, default=str), encoding="utf-8")
            line = {
                "files": files,
                "dupes": dupes,
                "repetitions": args.repetitions,
                "warmup": args.warmup,
                "verify": args.verify,
                "out": str(out_path),
                "duration_s": raw["duration_s"],
                "verified": raw["verification"]["all_restores_byte_equivalent"],
            }
            records.append(line)
            print(json.dumps(line), flush=True)
            if args.remove_datasets and dataset_dir.exists():
                shutil.rmtree(dataset_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
