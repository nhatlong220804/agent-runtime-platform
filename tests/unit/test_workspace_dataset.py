from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from agent_platform.workspace import build_manifest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "gen_workspace.py"


def load_gen_module():
    spec = importlib.util.spec_from_file_location("gen_workspace_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gen = load_gen_module()

FIXED = dict(run_id="run-gen", attempt=1, created_at="2026-12-17T09:00:00Z")


def test_generator_is_deterministic_by_seed(tmp_path):
    first = gen.generate_dataset(tmp_path / "a", files=60, dupes=0.3, seed=11)
    second = gen.generate_dataset(tmp_path / "b", files=60, dupes=0.3, seed=11)
    assert first == second
    assert build_manifest(tmp_path / "a", **FIXED).to_bytes() == build_manifest(
        tmp_path / "b", **FIXED
    ).to_bytes()


def test_generator_dupe_ratio_and_size_classes(tmp_path):
    for dupes in (0.0, 0.3, 0.7):
        stats = gen.generate_dataset(
            tmp_path / f"d-{dupes}", files=100, dupes=dupes, seed=42
        )
        manifest = build_manifest(tmp_path / f"d-{dupes}", **FIXED)
        assert manifest.stats.files == 100
        assert manifest.stats.unique_blobs == stats["unique_blobs"]
        assert stats["dedup_ratio"] == round(1 - stats["unique_blobs"] / 100, 6)
        assert sum(c["file_count"] for c in stats["size_classes"]) == 100
        assert manifest.stats.total_bytes == stats["total_bytes"]


def test_different_seed_changes_content(tmp_path):
    gen.generate_dataset(tmp_path / "a", files=10, dupes=0.0, seed=1)
    gen.generate_dataset(tmp_path / "b", files=10, dupes=0.0, seed=2)
    ma = build_manifest(tmp_path / "a", **FIXED)
    mb = build_manifest(tmp_path / "b", **FIXED)
    assert [e.sha256 for e in ma.entries if e.type == "file"] != [
        e.sha256 for e in mb.entries if e.type == "file"
    ]


def test_existing_dataset_requires_overwrite_flag(tmp_path):
    gen.generate_dataset(tmp_path / "data", files=5, dupes=0.0, seed=3)
    with pytest.raises(FileExistsError):
        gen.generate_dataset(tmp_path / "data", files=5, dupes=0.0, seed=3)
    gen.generate_dataset(tmp_path / "data", files=6, dupes=0.0, seed=3, overwrite=True)
    assert build_manifest(tmp_path / "data", **FIXED).stats.files == 6


@pytest.mark.parametrize("kwargs", [{"files": 0}, {"dupes": -0.1}, {"dupes": 1.0}])
def test_invalid_generator_args_rejected(tmp_path, kwargs):
    with pytest.raises(ValueError):
        gen.generate_dataset(tmp_path / "x", **kwargs)
