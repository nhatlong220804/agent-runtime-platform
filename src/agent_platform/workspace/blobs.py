"""Content-addressed blob store (M2-T07).

Blobs live at ``<store>/blobs/sha256/<first2>/<full64>``. Writes go to a temp file in the same
directory and are published with ``os.replace``; readers verify size and SHA-256 and fail closed
with an error naming the blob.
"""

from __future__ import annotations

import hashlib
import itertools
import os
import re
import threading
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from .manifest import Manifest, ManifestError

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_RUN_RE = re.compile(r"[^A-Za-z0-9_-]")
CHUNK_SIZE = 1024 * 1024


class BlobStoreError(ValueError):
    """Base class for blob store failures."""


class BlobMissingError(BlobStoreError):
    """A referenced blob does not exist in the store."""


class BlobCorruptError(BlobStoreError):
    """A blob exists but its size or SHA-256 does not match its key."""


def _atomic_write(dest: Path, write: Callable[[BinaryIO], None]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("wb") as handle:
            write(handle)
            handle.flush()
        os.replace(tmp, dest)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _hash_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


class BlobStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.blobs_dir = self.root / "blobs" / "sha256"
        self._blobs_dir_str = str(self.blobs_dir)
        self._tmp_dir = self.root / "tmp"
        self._tmp_dir_str = str(self._tmp_dir)
        self._tmp_ready = False
        self._shards_ready: set[str] = set()
        self._tmp_counter = itertools.count(1)
        self._locks_guard = threading.Lock()
        self._digest_locks: dict[str, threading.Lock] = {}

    def _lock_for(self, digest: str) -> threading.Lock:
        with self._locks_guard:
            return self._digest_locks.setdefault(digest, threading.Lock())

    def _fast_path(self, sha256: str) -> str:
        return os.path.join(self._blobs_dir_str, sha256[:2], sha256)

    def _ensure_tmp_dir(self) -> None:
        if self._tmp_ready:
            return
        with self._locks_guard:
            if not self._tmp_ready:
                os.makedirs(self._tmp_dir_str, exist_ok=True)
                self._tmp_ready = True

    def _ensure_shard(self, sha256: str) -> None:
        prefix = sha256[:2]
        if prefix in self._shards_ready:
            return
        with self._locks_guard:
            if prefix not in self._shards_ready:
                os.makedirs(os.path.join(self._blobs_dir_str, prefix), exist_ok=True)
                self._shards_ready.add(prefix)

    def path_for(self, sha256: str) -> Path:
        if not isinstance(sha256, str) or not _SHA_RE.match(sha256):
            raise ValueError(f"invalid sha256 digest: {sha256!r}")
        return self.blobs_dir / sha256[:2] / sha256

    def _store_blob(self, dest: Path, digest: str, writer: Callable[[BinaryIO], None]) -> None:
        with self._lock_for(digest):
            if dest.is_file():
                try:
                    self.verify(digest)
                    return
                except BlobStoreError:
                    pass  # corrupt existing blob: replace it with the correct content
            try:
                _atomic_write(dest, writer)
            except OSError:
                # Concurrent processes writing identical content can race on os.replace (Windows
                # sharing violations); the blob is identical by content, so verify the winner.
                if dest.is_file():
                    self.verify(digest)
                    return
                raise

    def put_bytes(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        dest = self.path_for(digest)

        def writer(handle: BinaryIO) -> None:
            handle.write(data)

        self._store_blob(dest, digest, writer)
        return digest

    def put_file(self, src: str | Path) -> str:
        source = Path(src)
        digest = _hash_path(source)
        dest = self.path_for(digest)

        def writer(handle: BinaryIO) -> None:
            check = hashlib.sha256()
            with source.open("rb") as inp:
                while True:
                    chunk = inp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    check.update(chunk)
                    handle.write(chunk)
            if check.hexdigest() != digest:
                raise BlobStoreError(f"source changed while storing blob: {source}")

        self._store_blob(dest, digest, writer)
        return digest

    def has_blob(self, sha256: str) -> bool:
        if not isinstance(sha256, str) or not _SHA_RE.match(sha256):
            raise ValueError(f"invalid sha256 digest: {sha256!r}")
        return os.path.isfile(self._fast_path(sha256))

    def ingest_file(self, src: str | Path) -> tuple[str, int]:
        """Hash and store a source file in one streaming pass (temp file + os.replace).

        If the content-addressed blob already exists, the streamed temp file is discarded:
        a present blob is reused (dedup). Integrity of existing blobs is verified on read.
        """
        source = os.fspath(src)
        self._ensure_tmp_dir()
        tmp = os.path.join(
            self._tmp_dir_str,
            f"ingest-{os.getpid()}-{next(self._tmp_counter)}.tmp",
        )
        digest = hashlib.sha256()
        size = 0
        try:
            with open(source, "rb") as inp, open(tmp, "wb") as out:
                while True:
                    chunk = inp.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    digest.update(chunk)
                    out.write(chunk)
                    size += len(chunk)
            hexdigest = digest.hexdigest()
            dest = self._fast_path(hexdigest)
            with self._lock_for(hexdigest):
                if os.path.isfile(dest):
                    os.unlink(tmp)
                    return hexdigest, size
                self._ensure_shard(hexdigest)
                try:
                    os.replace(tmp, dest)
                except OSError:
                    if os.path.isfile(dest):
                        os.unlink(tmp)
                        return hexdigest, size
                    raise
            return hexdigest, size
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def get_bytes(self, sha256: str, expected_size: int | None = None) -> bytes:
        return self.read_verified(sha256, expected_size)

    def verify(self, sha256: str, expected_size: int | None = None) -> None:
        if not isinstance(sha256, str) or not _SHA_RE.match(sha256):
            raise ValueError(f"invalid sha256 digest: {sha256!r}")
        path = self._fast_path(sha256)
        if not os.path.isfile(path):
            raise BlobMissingError(f"blob missing: {sha256}")
        digest = hashlib.sha256()
        size = 0
        with open(path, "rb") as handle:
            while True:
                chunk = handle.read(CHUNK_SIZE)
                if not chunk:
                    break
                digest.update(chunk)
                size += len(chunk)
        if expected_size is not None and size != expected_size:
            raise BlobCorruptError(
                f"blob corrupt: {sha256} (size {size} != expected {expected_size})"
            )
        if digest.hexdigest() != sha256:
            raise BlobCorruptError(f"blob corrupt: {sha256} (sha256 mismatch)")

    def read_verified(self, sha256: str, expected_size: int | None = None) -> bytes:
        if not isinstance(sha256, str) or not _SHA_RE.match(sha256):
            raise ValueError(f"invalid sha256 digest: {sha256!r}")
        path = self._fast_path(sha256)
        if not os.path.isfile(path):
            raise BlobMissingError(f"blob missing: {sha256}")
        with open(path, "rb") as handle:
            data = handle.read()
        if expected_size is not None and len(data) != expected_size:
            raise BlobCorruptError(
                f"blob corrupt: {sha256} (size {len(data)} != expected {expected_size})"
            )
        if hashlib.sha256(data).hexdigest() != sha256:
            raise BlobCorruptError(f"blob corrupt: {sha256} (sha256 mismatch)")
        return data

    # -- manifests ---------------------------------------------------------

    def manifest_path(self, run_id: str, attempt: int) -> Path:
        if not isinstance(run_id, str) or not run_id:
            raise ValueError("run_id must be a non-empty string")
        if not isinstance(attempt, int) or isinstance(attempt, bool) or attempt < 1:
            raise ValueError("attempt must be an integer >= 1")
        safe_run = _SAFE_RUN_RE.sub("_", run_id) or "run"
        return self.root / "manifests" / safe_run / f"{attempt}.json"

    def save_manifest(self, manifest: Manifest) -> Path:
        path = self.manifest_path(manifest.run_id, manifest.attempt)
        if path.parent.is_dir():
            newer = [
                int(existing.stem)
                for existing in path.parent.glob("*.json")
                if existing.stem.isdigit() and int(existing.stem) > manifest.attempt
            ]
            if newer:
                raise ManifestError(
                    f"stale attempt {manifest.attempt} for run {manifest.run_id}: "
                    f"newer manifest exists ({max(newer)})"
                )
        data = manifest.to_bytes()
        if path.exists():
            existing = path.read_bytes()
            if existing == data:
                return path
            raise ManifestError(
                "manifest already exists with different content: "
                f"{manifest.run_id}/{manifest.attempt}"
            )

        def writer(handle: BinaryIO) -> None:
            handle.write(data)

        _atomic_write(path, writer)
        return path

    def load_manifest(self, run_id: str, attempt: int) -> Manifest:
        path = self.manifest_path(run_id, attempt)
        if not path.is_file():
            raise ManifestError(f"manifest missing: {run_id}/{attempt}")
        return Manifest.from_bytes(path.read_bytes())
