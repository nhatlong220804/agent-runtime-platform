from __future__ import annotations

import dataclasses
import json
import os
import stat

import pytest

from agent_platform.workspace.manifest import (
    Manifest,
    ManifestEntry,
    ManifestError,
    build_manifest,
)

FIXED = dict(run_id="run-1", attempt=1, created_at="2026-12-17T09:00:00Z")


def write(root, rel: str, data: bytes, mode: int = 0o644):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.chmod(path, mode) if os.name != "nt" else None
    return path


def entry(**over):
    payload = {"path": "a.txt", "type": "file", "size": 1, "mode": "0644", "sha256": "0" * 64}
    payload.update(over)
    return payload


def manifest_bytes(entries, **over):
    payload = {
        "schema_version": 1,
        "run_id": "run-1",
        "attempt": 1,
        "created_at": "2026-12-17T09:00:00Z",
        "root": "/work",
        "entries": entries,
        "stats": {
            "files": 0,
            "dirs": 0,
            "symlinks": 0,
            "total_bytes": 0,
            "unique_blobs": 0,
            "unique_bytes": 0,
            "dedup_ratio": 0.0,
        },
    }
    payload.update(over)
    return json.dumps(payload).encode("utf-8")


def test_build_manifest_entries_sorted_and_stats(tmp_path):
    write(tmp_path, "z.txt", b"last")
    write(tmp_path, "a.txt", b"hello")
    write(tmp_path, "sub/b.txt", b"hello")
    write(tmp_path, "sub/c.bin", b"xyz")
    (tmp_path / "emptydir").mkdir()

    m = build_manifest(tmp_path, **FIXED)
    assert m.schema_version == 1
    assert m.root == "/work"
    assert [e.path for e in m.entries] == [
        "a.txt",
        "emptydir",
        "sub",
        "sub/b.txt",
        "sub/c.bin",
        "z.txt",
    ]
    by_path = {e.path: e for e in m.entries}
    assert by_path["a.txt"].type == "file"
    assert by_path["a.txt"].size == 5
    assert by_path["a.txt"].sha256 == by_path["sub/b.txt"].sha256
    assert by_path["emptydir"].type == "dir"
    assert by_path["emptydir"].size is None
    assert by_path["sub"].type == "dir"
    assert m.stats.files == 4
    assert m.stats.dirs == 2
    assert m.stats.symlinks == 0
    assert m.stats.total_bytes == 5 + 5 + 3 + 4
    assert m.stats.unique_bytes == 5 + 3 + 4
    assert m.stats.unique_blobs == 3
    assert m.stats.dedup_ratio == round(1 - 3 / 4, 6)


def test_manifest_bytes_are_deterministic(tmp_path):
    root_a = tmp_path / "tree"
    write(root_a, "b.txt", b"beta")
    write(root_a, "dir/a.txt", b"alpha")
    first = build_manifest(root_a, **FIXED).to_bytes()

    # Same content built again; mtime changes must not matter.
    os.utime(root_a / "b.txt", (1_700_000_000, 1_700_000_000))
    second = build_manifest(root_a, **FIXED).to_bytes()
    assert first == second

    # Same tree written in a different creation order gives identical bytes.
    root_b = tmp_path / "other"
    write(root_b, "dir/a.txt", b"alpha")
    write(root_b, "b.txt", b"beta")
    third = build_manifest(root_b, **FIXED).to_bytes()
    assert first == third

    parsed = json.loads(first)
    assert [e["path"] for e in parsed["entries"]] == ["b.txt", "dir", "dir/a.txt"]
    assert first.endswith(b"\n")


def test_empty_tree_manifest(tmp_path):
    m = build_manifest(tmp_path, **FIXED)
    assert m.entries == []
    assert m.stats.files == 0 and m.stats.dirs == 0
    assert m.stats.dedup_ratio == 0.0
    assert Manifest.from_bytes(m.to_bytes()).to_bytes() == m.to_bytes()


def test_roundtrip_preserves_entry_fields(tmp_path):
    write(tmp_path, "file.txt", b"abc")
    m = build_manifest(tmp_path, **FIXED)
    loaded = Manifest.from_bytes(m.to_bytes())
    assert loaded == m
    file_entry = loaded.entries[0]
    assert file_entry.type == "file"
    assert file_entry.size == 3
    assert file_entry.mode is not None and len(file_entry.mode) in (3, 4)
    assert len(file_entry.sha256 or "") == 64


def test_symlink_entry_roundtrip_and_escape_rejected(tmp_path):
    link = tmp_path / "out" / "link"
    link.parent.mkdir()
    try:
        os.symlink("file.txt", link)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation not permitted on this Windows user")
    m = build_manifest(tmp_path, **FIXED)
    link_entry = [e for e in m.entries if e.path == "out/link"][0]
    assert link_entry.type == "symlink" and link_entry.target == "file.txt"
    assert Manifest.from_bytes(m.to_bytes()) == m

    outside = tmp_path / "escape"
    try:
        os.symlink("../outside.txt", outside)
    except (OSError, NotImplementedError):
        return
    with pytest.raises(ManifestError):
        build_manifest(tmp_path, **FIXED)


@pytest.mark.parametrize("version", [0, 2, "1", None])
def test_unknown_schema_version_rejected(version):
    with pytest.raises(ManifestError):
        Manifest.from_bytes(manifest_bytes([], schema_version=version))


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/abs",
        "../up",
        "a/../b",
        "a//b",
        "./a",
        "a\\b",
        "C:/win",
        "a/./b",
        "trailing/",
    ],
)
def test_malicious_or_malformed_paths_rejected(path):
    with pytest.raises(ManifestError):
        Manifest.from_bytes(manifest_bytes([entry(path=path)]))


@pytest.mark.parametrize(
    "target",
    ["/etc/passwd", "../../secret", "..", "C:/x", "a\\b", "", "a/../../../b"],
)
def test_escaping_or_invalid_symlink_targets_rejected(target):
    bad = {"path": "out/link", "type": "symlink", "target": target}
    with pytest.raises(ManifestError):
        Manifest.from_bytes(manifest_bytes([bad]))


def test_symlink_target_inside_root_is_allowed():
    good = {"path": "out/link", "type": "symlink", "target": "../data/a.csv"}
    loaded = Manifest.from_bytes(manifest_bytes([good]))
    assert loaded.entries[0].target == "../data/a.csv"


def test_entries_must_be_sorted_and_unique():
    b = entry(path="b.txt", sha256="1" * 64)
    a = entry(path="a.txt", sha256="2" * 64)
    with pytest.raises(ManifestError):
        Manifest.from_bytes(manifest_bytes([b, a]))
    with pytest.raises(ManifestError):
        Manifest.from_bytes(manifest_bytes([a, a]))


@pytest.mark.parametrize(
    "bad",
    [
        entry(size=-1),
        entry(size="1"),
        entry(sha256="not-a-hash"),
        entry(mode="9999"),
        entry(type="hardlink"),
    ],
)
def test_invalid_file_entries_rejected(bad):
    with pytest.raises(ManifestError):
        Manifest.from_bytes(manifest_bytes([bad]))


def test_manifest_entry_mode_is_low_12_bits(tmp_path):
    path = write(tmp_path, "x.sh", b"#!/bin/sh\n")
    os.chmod(path, 0o755)
    m = build_manifest(tmp_path, **FIXED)
    file_entry = [e for e in m.entries if e.path == "x.sh"][0]
    if os.name != "nt":
        assert file_entry.mode == "0755"
    else:
        assert stat.S_IMODE(path.stat().st_mode) >= 0
        assert file_entry.mode is not None


def test_manifest_entry_is_frozen():
    e = ManifestEntry(path="a", type="dir")
    with pytest.raises(dataclasses.FrozenInstanceError):
        e.path = "b"  # type: ignore[misc]
