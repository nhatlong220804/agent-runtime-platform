"""M6-T08 unit tests: workspace manifest verification command used by the runbook."""

from __future__ import annotations

import json
from pathlib import Path

from agent_platform.workspace.blobs import BlobStore
from agent_platform.workspace.snapshot import snapshot_workspace
from agent_platform.workspace.verify import main, verify_manifest


def _snapshot(tmp_path: Path) -> tuple[Path, Path, Path]:
    workspace = tmp_path / "workspace"
    (workspace / "nested").mkdir(parents=True)
    (workspace / "a.txt").write_text("alpha", encoding="utf-8")
    (workspace / "nested" / "b.txt").write_text("beta", encoding="utf-8")
    store_dir = tmp_path / "store"
    store = BlobStore(store_dir)
    manifest = snapshot_workspace(
        workspace,
        store,
        run_id="run-verify",
        attempt=1,
        created_at="2026-12-24T00:00:00Z",
    )
    return store.manifest_path(manifest.run_id, manifest.attempt), store_dir, workspace


def test_verify_manifest_reports_entries_blobs_and_bytes(tmp_path, capsys):
    manifest_path, store_dir, _workspace = _snapshot(tmp_path)
    stats = verify_manifest(manifest_path, store_dir)
    assert stats == {
        "entries": 3,  # nested dir + 2 files
        "blobs": 2,
        "logical_bytes": 9,
        "unique_bytes": 9,
    }
    assert main(["--manifest", str(manifest_path), "--store", str(store_dir)]) == 0
    assert "ok entries=3 blobs=2 logical_bytes=9 unique_bytes=9" in capsys.readouterr().out


def test_verify_manifest_detects_corrupt_or_missing_blob(tmp_path, capsys):
    manifest_path, store_dir, _workspace = _snapshot(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    file_entry = next(entry for entry in manifest["entries"] if entry["type"] == "file")
    blob_path = BlobStore(store_dir).path_for(file_entry["sha256"])
    blob_path.write_bytes(b"tampered")
    assert main(["--manifest", str(manifest_path), "--store", str(store_dir)]) == 1
    assert "corrupt:" in capsys.readouterr().err
    blob_path.unlink()
    assert main(["--manifest", str(manifest_path), "--store", str(store_dir)]) == 1
    assert "corrupt:" in capsys.readouterr().err
    missing_manifest = tmp_path / "missing.json"
    assert main(["--manifest", str(missing_manifest), "--store", str(store_dir)]) == 1
    assert "corrupt:" in capsys.readouterr().err
