from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from agent_platform.workspace.blobs import (
    BlobCorruptError,
    BlobMissingError,
    BlobStore,
    BlobStoreError,
)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_put_bytes_writes_content_addressed_blob(tmp_path):
    store = BlobStore(tmp_path)
    data = b"hello workspace"
    digest = store.put_bytes(data)
    assert digest == sha(data)
    blob = tmp_path / "blobs" / "sha256" / digest[:2] / digest
    assert blob.read_bytes() == data
    assert store.get_bytes(digest) == data
    assert store.verify(digest) is None


def test_put_bytes_same_content_is_idempotent_and_leaves_no_temp_files(tmp_path):
    store = BlobStore(tmp_path)
    first = store.put_bytes(b"same")
    second = store.put_bytes(b"same")
    assert first == second
    blob_dir = tmp_path / "blobs" / "sha256" / first[:2]
    assert [p.name for p in blob_dir.iterdir()] == [first]


def test_put_file_streams_from_source(tmp_path):
    src = tmp_path / "input.bin"
    payload = os.urandom(200_000)
    src.write_bytes(payload)
    store = BlobStore(tmp_path / "store")
    digest = store.put_file(src)
    assert digest == sha(payload)
    assert store.get_bytes(digest) == payload


def test_missing_blob_fails_closed(tmp_path):
    store = BlobStore(tmp_path)
    digest = sha(b"never written")
    with pytest.raises(BlobMissingError) as excinfo:
        store.get_bytes(digest)
    assert digest in str(excinfo.value)
    assert isinstance(excinfo.value, BlobStoreError)
    with pytest.raises(BlobMissingError):
        store.verify(digest)


def test_corrupt_blob_fails_closed_and_names_the_blob(tmp_path):
    store = BlobStore(tmp_path)
    digest = store.put_bytes(b"original content")
    blob = store.path_for(digest)
    blob.write_bytes(b"tampered content")  # same or different length must both fail
    with pytest.raises(BlobCorruptError) as excinfo:
        store.get_bytes(digest)
    assert digest in str(excinfo.value)
    with pytest.raises(BlobCorruptError):
        store.verify(digest)


def test_verify_checks_expected_size(tmp_path):
    store = BlobStore(tmp_path)
    digest = store.put_bytes(b"12345")
    store.verify(digest, expected_size=5)
    with pytest.raises(BlobCorruptError):
        store.verify(digest, expected_size=4)


@pytest.mark.parametrize("bad", ["", "abc", "A" * 64, "g" * 64, "../" + "a" * 61])
def test_invalid_digest_rejected(tmp_path, bad):
    store = BlobStore(tmp_path)
    with pytest.raises(ValueError):
        store.path_for(bad)


def test_atomic_write_cleans_temp_file_when_replace_fails(tmp_path, monkeypatch):
    store = BlobStore(tmp_path)

    def boom(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr("agent_platform.workspace.blobs.os.replace", boom)
    with pytest.raises(OSError):
        store.put_bytes(b"abc")
    blobs_root = tmp_path / "blobs" / "sha256"
    blob_dirs = list(blobs_root.glob("*")) if blobs_root.exists() else []
    files = [p for d in blob_dirs for p in d.iterdir()]
    assert files == []


def test_concurrent_put_same_blob_is_safe(tmp_path):
    store = BlobStore(tmp_path)
    payload = b"concurrent content" * 1000
    with ThreadPoolExecutor(max_workers=4) as pool:
        digests = list(pool.map(lambda _: store.put_bytes(payload), range(8)))
    assert set(digests) == {sha(payload)}
    assert store.get_bytes(digests[0]) == payload
    blob_dir = tmp_path / "blobs" / "sha256" / digests[0][:2]
    assert [p.name for p in blob_dir.iterdir()] == [digests[0]]
