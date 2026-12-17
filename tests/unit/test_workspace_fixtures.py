"""Property and fixture tests for workspace manifest/snapshot/restore (M2-T08)."""

from __future__ import annotations

import hashlib
import os
import random
import stat
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_platform.workspace import (
    Manifest,
    ManifestEntry,
    ManifestError,
    ManifestStats,
    restore_workspace,
    snapshot_workspace,
)
from agent_platform.workspace.blobs import BlobStore

FIXED = dict(run_id="run-fixture", attempt=1, created_at="2026-12-17T09:00:00Z")


def write(root, rel: str, data: bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def tree_snapshot(root, *, include_mode: bool = False):
    result = {}
    for path in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            result[rel] = ("symlink", os.readlink(path), None)
        elif path.is_dir():
            result[rel] = ("dir", None, None)
        else:
            mode = stat.S_IMODE(path.lstat().st_mode) if include_mode else None
            result[rel] = ("file", path.read_bytes(), mode)
    return result


def assert_equivalent(src, dest) -> None:
    compare_modes = os.name == "posix"
    assert tree_snapshot(dest, include_mode=compare_modes) == tree_snapshot(
        src, include_mode=compare_modes
    )


def make_manifest(entries: list[ManifestEntry]) -> Manifest:
    return Manifest(
        schema_version=1,
        run_id="run-bad",
        attempt=1,
        created_at=FIXED["created_at"],
        root="/work",
        entries=entries,
        stats=ManifestStats(),
    )


def test_duplicate_content_restored_to_every_path(tmp_path):
    src = tmp_path / "src"
    shared = b"shared content" * 50
    write(src, "a.bin", shared)
    write(src, "nested/deep/b.bin", shared)
    write(src, "nested/c.txt", b"another")
    write(src, "c-copy.txt", b"another")
    write(src, "unique.bin", bytes(range(256)))

    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    assert manifest.stats.files == 5
    assert manifest.stats.unique_blobs == 3
    assert manifest.stats.total_bytes == len(shared) * 2 + len(b"another") * 2 + 256
    assert manifest.stats.dedup_ratio == round(1 - 3 / 5, 6)
    blob_files = [p for p in (tmp_path / "store" / "blobs").rglob("*") if p.is_file()]
    assert len(blob_files) == 3

    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert_equivalent(src, dest)
    assert (dest / "a.bin").read_bytes() == (dest / "nested/deep/b.bin").read_bytes()


def test_empty_files_and_empty_dirs(tmp_path):
    src = tmp_path / "src"
    (src / "empty-a").mkdir(parents=True)
    (src / "nested" / "empty-b").mkdir(parents=True)
    write(src, "zero.bin", b"")
    write(src, "nested/zero2.txt", b"")
    write(src, "nested/nonempty.txt", b"x")

    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    zero = [e for e in manifest.entries if e.path == "zero.bin"][0]
    assert zero.size == 0
    assert zero.sha256 == hashlib.sha256(b"").hexdigest()
    assert manifest.stats.unique_blobs == 2

    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert_equivalent(src, dest)
    assert (dest / "empty-a").is_dir()
    assert (dest / "nested" / "empty-b").is_dir()
    assert (dest / "zero.bin").read_bytes() == b""


def test_unicode_spaces_dotfiles_and_long_names(tmp_path):
    src = tmp_path / "src"
    # Keep the Windows test path under MAX_PATH; CI Linux exercises the longer name too.
    long_name = ("long-" + "a" * (30 if os.name == "nt" else 160)) + ".txt"
    entries = {
        "tài liệu/báo cáo 2026.txt": b"vietnamese",
        "日本語/ファイル.bin": b"japanese",
        "emoji dir/file-🚀.txt": b"emoji",
        ".hidden": b"dotfile",
        "parens (1) [v2] & plus.txt": b"punct",
        "deep/a/b/c/d/e/f/file.dat": b"nested",
        long_name: b"long-name",
    }
    for rel, data in entries.items():
        write(src, rel, data)

    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    assert len([e for e in manifest.entries if e.type == "file"]) == len(entries)
    assert [e.path for e in manifest.entries] == sorted(
        (e.path for e in manifest.entries), key=lambda p: p.encode("utf-8")
    )

    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert_equivalent(src, dest)


def test_large_file_roundtrip(tmp_path):
    src = tmp_path / "src"
    payload = (bytes(range(256)) * (4 * 1024)) * 5  # 5 MiB, 256-byte period
    write(src, "big/blob.bin", payload)
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    entry = [e for e in manifest.entries if e.path == "big/blob.bin"][0]
    assert entry.size == len(payload)
    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert (dest / "big/blob.bin").stat().st_size == len(payload)
    assert (dest / "big/blob.bin").read_bytes() == payload


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
def test_seeded_random_trees_restore_byte_equivalent(tmp_path, seed):
    rng = random.Random(seed)
    src = tmp_path / f"src-{seed}"
    src.mkdir()
    pool = [b"", b"alpha", b"beta" * 17, bytes(rng.randrange(256) for _ in range(64))]
    for d in range(rng.randint(1, 5)):
        (src / f"dir-{d}").mkdir()
        if rng.random() < 0.5:
            (src / f"dir-{d}" / "empty").mkdir()
    for i in range(rng.randint(5, 20)):
        depth = rng.randint(0, 2)
        parts = [f"dir-{rng.randrange(5)}" for _ in range(depth)] + [f"file-{i}.bin"]
        rel = "/".join(parts)
        if rng.random() < 0.5:
            data = rng.choice(pool)
        else:
            data = bytes(rng.randrange(256) for _ in range(rng.randint(0, 512)))
        write(src, rel, data)

    store = BlobStore(tmp_path / f"store-{seed}")
    manifest = snapshot_workspace(
        src, store, run_id=f"run-{seed}", attempt=1, created_at=FIXED["created_at"]
    )
    files = sum(1 for e in manifest.entries if e.type == "file")
    assert manifest.stats.files == files
    assert manifest.stats.total_bytes == sum(
        (src / e.path).stat().st_size for e in manifest.entries if e.type == "file"
    )
    dest = tmp_path / f"dest-{seed}"
    restore_workspace(manifest, store, dest)
    assert_equivalent(src, dest)


def test_posix_file_mode_is_restored(tmp_path):
    if os.name != "posix":
        pytest.skip("POSIX permission bits only")
    src = tmp_path / "src"
    script = write(src, "bin/run.sh", b"#!/bin/sh\necho ok\n") or src / "bin/run.sh"
    os.chmod(script, 0o750)
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert stat.S_IMODE((dest / "bin/run.sh").stat().st_mode) == 0o750


def test_symlink_escaping_workspace_rejected_on_snapshot(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    try:
        os.symlink("../outside.txt", src / "escape")
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation not permitted on this Windows user")
    store = BlobStore(tmp_path / "store")
    with pytest.raises(ManifestError):
        snapshot_workspace(src, store, **FIXED)
    assert not (tmp_path / "store" / "manifests").exists() or not any(
        (tmp_path / "store" / "manifests").rglob("*.json")
    )


def test_symlink_escape_inside_nested_workspace_rejected_on_snapshot(tmp_path):
    src = tmp_path / "src"
    (src / "out").mkdir(parents=True)
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    try:
        os.symlink("../../secret.txt", src / "out" / "link")
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation not permitted on this Windows user")
    store = BlobStore(tmp_path / "store")
    with pytest.raises(ManifestError):
        snapshot_workspace(src, store, **FIXED)


@pytest.mark.parametrize(
    "entry",
    [
        ManifestEntry(path="../escape.txt", type="file", size=1, mode="0644", sha256="0" * 64),
        ManifestEntry(path="/abs-escape.txt", type="file", size=1, mode="0644", sha256="0" * 64),
        ManifestEntry(path="a/../../escape.txt", type="file", size=1, mode="0644", sha256="0" * 64),
        ManifestEntry(path="C:/win-escape.txt", type="file", size=1, mode="0644", sha256="0" * 64),
        ManifestEntry(path="out/link", type="symlink", target="../../escape"),
        ManifestEntry(path="out/link2", type="symlink", target="/etc/passwd"),
    ],
)
def test_restore_rejects_malicious_entries_with_zero_writes_outside_dest(tmp_path, entry):
    store = BlobStore(tmp_path / "store")
    manifest = make_manifest([entry])
    dest = tmp_path / "restored"
    with pytest.raises(ManifestError):
        restore_workspace(manifest, store, dest)
    assert not dest.exists()
    assert not (tmp_path / "escape.txt").exists()
    assert not (tmp_path / "out").exists()


def test_malformed_manifest_bytes_fail_closed(tmp_path):
    cases = [
        b"not json",
        b"\xff\xfe\xfd",
        b'{"schema_version": 1}',
        b'{"schema_version": 1, "run_id": "r", "attempt": 1, "created_at": "t", '
        b'"root": "/work", "entries": "nope", "stats": {}}',
        b'{"schema_version": 1, "run_id": "r", "attempt": 1, "created_at": "t", '
        b'"root": "/work", "entries": [], "stats": {"files": 0}}',
    ]
    for raw in cases:
        with pytest.raises(ManifestError):
            Manifest.from_bytes(raw)


def test_stale_attempt_cannot_write_manifest_or_overwrite_newer_attempt(tmp_path):
    src_v1 = tmp_path / "src-v1"
    write(src_v1, "file.txt", b"older attempt")
    src_v2 = tmp_path / "src-v2"
    write(src_v2, "file.txt", b"newer attempt")
    store = BlobStore(tmp_path / "store")

    newer = snapshot_workspace(
        src_v2, store, run_id="run-stale", attempt=2, created_at=FIXED["created_at"]
    )
    newer_path = tmp_path / "store" / "manifests" / "run-stale" / "2.json"
    newer_bytes = newer_path.read_bytes()

    with pytest.raises(ManifestError):
        snapshot_workspace(
            src_v1, store, run_id="run-stale", attempt=1, created_at=FIXED["created_at"]
        )
    assert not (tmp_path / "store" / "manifests" / "run-stale" / "1.json").exists()
    assert newer_path.read_bytes() == newer_bytes

    # A later attempt is allowed and does not disturb the stored attempt 2 manifest.
    snapshot_workspace(
        src_v1, store, run_id="run-stale", attempt=3, created_at=FIXED["created_at"]
    )
    assert (tmp_path / "store" / "manifests" / "run-stale" / "3.json").exists()
    assert newer_path.read_bytes() == newer_bytes
    assert newer == store.load_manifest("run-stale", 2)


def test_partial_snapshot_failure_leaves_no_manifest_and_retry_succeeds(tmp_path, monkeypatch):
    src = tmp_path / "src"
    write(src, "a.txt", b"a" * 100)
    write(src, "b.txt", b"b" * 200)
    store = BlobStore(tmp_path / "store")
    original_ingest_file = BlobStore.ingest_file
    calls = {"count": 0}

    def flaky_ingest_file(self, path):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("simulated disk error")
        return original_ingest_file(self, path)

    monkeypatch.setattr(BlobStore, "ingest_file", flaky_ingest_file)
    manifest_path = tmp_path / "store" / "manifests" / FIXED["run_id"] / "1.json"
    with pytest.raises(OSError):
        snapshot_workspace(src, store, **FIXED)
    assert not manifest_path.exists()

    monkeypatch.setattr(BlobStore, "ingest_file", original_ingest_file)
    manifest = snapshot_workspace(src, store, **FIXED)
    assert manifest_path.exists()
    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert_equivalent(src, dest)


def test_concurrent_snapshots_and_restores_of_identical_content_are_safe(tmp_path):
    src = tmp_path / "src"
    for i in range(8):
        write(src, f"folder-{i % 3}/file-{i}.bin", f"content-{i % 4}".encode() * 200)

    store = BlobStore(tmp_path / "store")

    def do_snapshot(run_id: str):
        return snapshot_workspace(
            src, store, run_id=run_id, attempt=1, created_at=FIXED["created_at"]
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        manifests = list(pool.map(do_snapshot, ["run-a", "run-b"]))
    for manifest in manifests:
        assert manifest.stats.unique_blobs == 4
        for entry in manifest.entries:
            if entry.type == "file":
                store.verify(entry.sha256, expected_size=entry.size)
    assert store.load_manifest("run-a", 1) == manifests[0]
    assert store.load_manifest("run-b", 1) == manifests[1]

    def do_restore(args):
        manifest, dest = args
        restore_workspace(manifest, store, dest)
        return dest

    jobs = [(manifests[0], tmp_path / "restored-a"), (manifests[1], tmp_path / "restored-b")]
    with ThreadPoolExecutor(max_workers=2) as pool:
        restored = list(pool.map(do_restore, jobs))
    for dest in restored:
        assert_equivalent(src, dest)


def test_restore_write_failure_cleans_staging_without_partial_dest(tmp_path, monkeypatch):
    src = tmp_path / "src"
    write(src, "a.txt", b"alpha")
    write(src, "b.txt", b"beta")
    store = BlobStore(tmp_path / "store")
    manifest = snapshot_workspace(src, store, **FIXED)
    dest = tmp_path / "restored"

    def boom(src_path, dst_path):
        raise OSError("simulated write failure")

    monkeypatch.setattr("agent_platform.workspace.snapshot.os.replace", boom)
    with pytest.raises(OSError):
        restore_workspace(manifest, store, dest)
    assert not dest.exists()
    assert list(tmp_path.glob(".restored.tmp-*")) == []
