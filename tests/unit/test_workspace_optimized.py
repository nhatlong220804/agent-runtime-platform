"""Tests for M2-T09 snapshot/restore candidates: ingest, parallel jobs, incremental warm."""

from __future__ import annotations

import hashlib
import os

import pytest

from agent_platform.workspace import ManifestError, restore_workspace, snapshot_workspace
from agent_platform.workspace.blobs import BlobStore
from agent_platform.workspace.manifest import assemble_manifest, scan_tree

FIXED = dict(run_id="run-opt", attempt=1, created_at="2026-12-17T09:00:00Z")


def write(root, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def tree(root):
    result = {}
    for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[rel] = ("symlink", os.readlink(path))
        elif path.is_dir():
            result[rel] = ("dir", None)
        else:
            result[rel] = ("file", path.read_bytes())
    return result


def make_tree(tmp_path, root_name="src"):
    root = tmp_path / root_name
    for i in range(12):
        write(root, f"dir-{i % 3}/file-{i}.bin", f"content-{i % 4}".encode() * 50)
    write(root, "empty.bin", b"")
    (root / "empty-dir").mkdir(parents=True)
    return root


def test_ingest_file_hashes_and_stores_once(tmp_path, monkeypatch):
    store = BlobStore(tmp_path / "store")
    src = tmp_path / "data.bin"
    payload = b"stream me" * 500
    src.write_bytes(payload)
    digest, size = store.ingest_file(src)
    assert digest == hashlib.sha256(payload).hexdigest()
    assert size == len(payload)
    assert store.has_blob(digest) is True
    assert store.get_bytes(digest) == payload
    assert store.has_blob("0" * 64) is False

    # Second ingest of identical content reuses the existing blob (no os.replace needed).
    def fail_replace(src_path, dst_path):
        raise AssertionError("existing blob should not be replaced")

    monkeypatch.setattr("agent_platform.workspace.blobs.os.replace", fail_replace)
    digest2, size2 = store.ingest_file(src)
    assert (digest2, size2) == (digest, size)
    tmp_dir = tmp_path / "store" / "tmp"
    assert list(tmp_dir.iterdir()) == []


def test_invalid_jobs_rejected(tmp_path):
    src = make_tree(tmp_path)
    store = BlobStore(tmp_path / "store")
    for bad in (0, -1, True):
        with pytest.raises(ValueError):
            snapshot_workspace(src, store, **FIXED, jobs=bad)
    manifest = snapshot_workspace(src, store, **FIXED)
    for bad in (0, -1, False):
        with pytest.raises(ValueError):
            restore_workspace(manifest, store, tmp_path / "dest", jobs=bad)


def test_parallel_snapshot_matches_sequential_manifest_bytes(tmp_path):
    src = make_tree(tmp_path)
    seq_store = BlobStore(tmp_path / "store-seq")
    par_store = BlobStore(tmp_path / "store-par")
    seq_manifest = snapshot_workspace(
        src, seq_store, run_id="run-opt", attempt=1, created_at=FIXED["created_at"], jobs=1
    )
    par_manifest = snapshot_workspace(
        src, par_store, run_id="run-opt", attempt=1, created_at=FIXED["created_at"], jobs=4
    )
    assert par_manifest == seq_manifest
    assert par_manifest.to_bytes() == seq_manifest.to_bytes()
    assert par_manifest.stats.unique_blobs == 5

    for store, manifest in ((seq_store, seq_manifest), (par_store, par_manifest)):
        dest = tmp_path / f"dest-{id(store)}"
        restore_workspace(manifest, store, dest, jobs=4)
        assert tree(dest) == tree(src)


def test_incremental_warm_snapshot_reuses_existing_blobs(tmp_path, monkeypatch):
    src = make_tree(tmp_path)
    store = BlobStore(tmp_path / "store")
    original_put_file = BlobStore.put_file
    first = snapshot_workspace(src, store, **FIXED)

    # All blobs already exist: incremental warm snapshot must not call put_file/ingest_file.
    def fail_put_file(self, path):
        raise AssertionError("warm snapshot must not rewrite existing blobs")

    def fail_ingest_file(self, path):
        raise AssertionError("incremental snapshot must not ingest existing blobs")

    monkeypatch.setattr(BlobStore, "put_file", fail_put_file)
    monkeypatch.setattr(BlobStore, "ingest_file", fail_ingest_file)
    warm = snapshot_workspace(
        src, store, run_id="run-opt", attempt=2, created_at=FIXED["created_at"], incremental=True
    )
    assert warm.to_bytes() == first.to_bytes().replace(b'"attempt":1', b'"attempt":2')

    # New and modified files are copied only when their blob is missing.
    write(src, "new.txt", b"brand new content")
    write(src, "dir-0/file-0.bin", b"changed content" * 10)
    calls = []

    def counting_put_file(self, path):
        calls.append(str(path))
        return original_put_file(self, path)

    monkeypatch.setattr(BlobStore, "put_file", counting_put_file)
    updated = snapshot_workspace(
        src, store, run_id="run-opt", attempt=3, created_at=FIXED["created_at"], incremental=True
    )
    assert len(calls) == 2
    assert updated.stats.files == warm.stats.files + 1
    dest = tmp_path / "dest"
    restore_workspace(updated, store, dest, jobs=3)
    assert tree(dest) == tree(src)


def test_parallel_restore_failure_cleans_staging(tmp_path, monkeypatch):
    src = make_tree(tmp_path)
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED, jobs=2)
    dest = tmp_path / "dest"

    def boom(src_path, dst_path):
        raise OSError("simulated parallel write failure")

    monkeypatch.setattr("agent_platform.workspace.snapshot.os.replace", boom)
    with pytest.raises(OSError):
        restore_workspace(manifest, store, dest, jobs=3)
    assert not dest.exists()
    assert list(tmp_path.glob(".dest.tmp-*")) == []


def test_restore_retries_transient_permission_error_on_final_swap(tmp_path, monkeypatch):
    src = make_tree(tmp_path)
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    dest = tmp_path / "dest"
    original_replace = os.replace
    attempts = {"count": 0}

    def flaky_replace(src_path, dst_path):
        if str(dst_path).endswith("dest") and attempts["count"] < 2:
            attempts["count"] += 1
            raise PermissionError("transient scanner lock")
        return original_replace(src_path, dst_path)

    monkeypatch.setattr("agent_platform.workspace.snapshot.os.replace", flaky_replace)
    restore_workspace(manifest, store, dest, jobs=2)
    assert attempts["count"] == 2
    assert tree(dest) == tree(src)


def test_manifest_missing_file_result_raises(tmp_path):
    src = make_tree(tmp_path)
    tree_scan = scan_tree(src)
    assert tree_scan.files
    with pytest.raises(ManifestError):
        assemble_manifest(
            tree_scan,
            {},
            run_id="run-opt",
            attempt=1,
            created_at=FIXED["created_at"],
        )
