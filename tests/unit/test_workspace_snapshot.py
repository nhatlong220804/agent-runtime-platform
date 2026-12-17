from __future__ import annotations

import os

import pytest

from agent_platform.workspace import (
    Manifest,
    ManifestError,
    build_manifest,
    restore_workspace,
    snapshot_workspace,
)
from agent_platform.workspace.blobs import BlobCorruptError, BlobMissingError, BlobStore

FIXED = dict(run_id="run-1", attempt=1, created_at="2026-12-17T09:00:00Z")


def write(root, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def tree(root):
    """Map relative posix path -> (type, bytes or target)."""
    result = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[rel] = ("symlink", os.readlink(path))
        elif path.is_dir():
            result[rel] = ("dir", None)
        else:
            result[rel] = ("file", path.read_bytes())
    return result


def make_source(tmp_path):
    src = tmp_path / "src"
    write(src, "a.txt", b"hello")
    write(src, "dir/b.txt", b"hello")
    write(src, "dir/c.bin", b"unique bytes")
    (src / "empty").mkdir(parents=True)
    return src


def test_snapshot_stores_blobs_and_manifest_atomically(tmp_path):
    src = make_source(tmp_path)
    store_root = tmp_path / "store"
    store = BlobStore(store_root)
    manifest = snapshot_workspace(src, store, **FIXED)

    assert manifest == build_manifest(src, **FIXED)
    blobs_dir = store_root / "blobs" / "sha256"
    blob_files = [p for p in blobs_dir.rglob("*") if p.is_file()]
    assert len(blob_files) == 2  # duplicate a.txt/dir/b.txt stored once
    manifest_path = store_root / "manifests" / "run-1" / "1.json"
    assert manifest_path.read_bytes() == manifest.to_bytes()
    assert Manifest.from_bytes(manifest_path.read_bytes()) == manifest


def test_restore_roundtrip_is_byte_equivalent(tmp_path):
    src = make_source(tmp_path)
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)

    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert tree(dest) == tree(src)
    assert (dest / "empty").is_dir()


def test_restore_symlink_when_supported(tmp_path):
    src = make_source(tmp_path)
    link = src / "dir" / "link.txt"
    try:
        os.symlink("../a.txt", link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation not permitted on this Windows user")
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert (dest / "dir" / "link.txt").is_symlink()
    assert os.readlink(dest / "dir" / "link.txt") == "../a.txt"
    assert (dest / "dir" / "link.txt").read_bytes() == b"hello"


def test_corrupt_blob_fails_closed_and_leaves_no_partial_destination(tmp_path):
    src = make_source(tmp_path)
    store_root = tmp_path / "store"
    store = BlobStore(store_root)
    manifest = snapshot_workspace(src, store, **FIXED)
    file_entry = [e for e in manifest.entries if e.path == "dir/c.bin"][0]
    blob = store.path_for(file_entry.sha256)
    blob.write_bytes(b"corrupted bytes!!")

    dest = tmp_path / "restored"
    with pytest.raises(BlobCorruptError) as excinfo:
        restore_workspace(manifest, store, dest)
    assert file_entry.sha256 in str(excinfo.value)
    assert not dest.exists()
    leftovers = list(tmp_path.glob(".restored.tmp-*"))
    assert leftovers == []


def test_missing_blob_fails_closed_and_leaves_no_partial_destination(tmp_path):
    src = make_source(tmp_path)
    store_root = tmp_path / "store"
    store = BlobStore(store_root)
    manifest = snapshot_workspace(src, store, **FIXED)
    file_entry = [e for e in manifest.entries if e.path == "a.txt"][0]
    store.path_for(file_entry.sha256).unlink()

    dest = tmp_path / "restored"
    with pytest.raises(BlobMissingError) as excinfo:
        restore_workspace(manifest, store, dest)
    assert file_entry.sha256 in str(excinfo.value)
    assert not dest.exists()


def test_restore_rejects_non_empty_destination(tmp_path):
    src = make_source(tmp_path)
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    dest = tmp_path / "occupied"
    dest.mkdir()
    (dest / "existing.txt").write_text("keep me")
    with pytest.raises(ManifestError):
        restore_workspace(manifest, store, dest)
    assert (dest / "existing.txt").read_text() == "keep me"


def test_restore_rejects_directly_constructed_unsafe_manifest(tmp_path):
    store = BlobStore(tmp_path / "store")
    digest = store.put_bytes(b"x")
    src = tmp_path / "src"
    write(src, "a.txt", b"x")
    manifest = build_manifest(src, **FIXED)
    # build a manifest object bypassing from_bytes validation by mutating a copy dict
    payload = manifest.to_dict()
    payload["entries"][0]["path"] = "../escape.txt"
    unsafe = Manifest(
        schema_version=1,
        run_id="run-1",
        attempt=1,
        created_at=FIXED["created_at"],
        root="/work",
        entries=[type(manifest.entries[0])(
            path="../escape.txt", type="file", size=1, mode="0644", sha256=digest
        )],
        stats=manifest.stats,
    )
    dest = tmp_path / "restored"
    with pytest.raises(ManifestError):
        restore_workspace(unsafe, store, dest)
    assert not dest.exists()
    assert not (tmp_path / "escape.txt").exists()


def test_snapshot_refuses_to_overwrite_manifest_with_different_bytes(tmp_path):
    src = make_source(tmp_path)
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    manifest_path = tmp_path / "store" / "manifests" / "run-1" / "1.json"
    original = manifest_path.read_bytes()

    manifest_path.write_bytes(b"different\n")
    with pytest.raises(ManifestError):
        store.save_manifest(manifest)
    assert manifest_path.read_bytes() == b"different\n"
    # restoring original bytes makes save idempotent
    manifest_path.write_bytes(original)
    store.save_manifest(manifest)
    assert manifest_path.read_bytes() == original
