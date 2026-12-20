"""Workspace snapshot and fail-closed restore (M2-T07 optimised in M2-T09).

Candidates compared in the M2 benchmark:
- sequential single-pass streaming ingest into the content-addressed store (dedup);
- parallel file ingest/hash with ``jobs > 1`` (manifest stays deterministic because entries are
  sorted after processing);
- incremental/warm snapshot (``incremental=True``): hash files and reuse blobs already present in
  the store (present-blob check) without rewriting them;
- parallel restore writes into a staging directory, verifying blobs on read and files after write.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .blobs import BlobCorruptError, BlobStore
from .manifest import (
    Manifest,
    ManifestEntry,
    ManifestError,
    ScannedFile,
    assemble_manifest,
    hash_file,
    scan_tree,
)


def _check_jobs(jobs: int) -> None:
    if isinstance(jobs, bool) or not isinstance(jobs, int) or jobs < 1:
        raise ValueError("jobs must be an integer >= 1")


def _ingest_one(store: BlobStore, scanned: ScannedFile) -> tuple[str, tuple[int, str]]:
    digest, size = store.ingest_file(scanned.abs_path)
    return scanned.path, (size, digest)


def _hash_one(scanned: ScannedFile) -> tuple[str, tuple[int, str]]:
    return scanned.path, hash_file(scanned.abs_path)


def _put_checked(store: BlobStore, scanned: ScannedFile, expected: str) -> None:
    digest = store.put_file(scanned.abs_path)
    if digest != expected:
        raise ManifestError(f"workspace changed during snapshot: {scanned.path}")


def _split_chunks(items: list, jobs: int) -> list[list]:
    """Split into at most `jobs` balanced chunks; fixed deterministic partition."""
    if not items:
        return []
    count = min(jobs, len(items))
    size = (len(items) + count - 1) // count
    return [items[i : i + size] for i in range(0, len(items), size)]


def snapshot_workspace(
    workspace: str | Path,
    store: BlobStore,
    *,
    run_id: str,
    attempt: int,
    created_at: str,
    root_label: str = "/work",
    jobs: int = 1,
    incremental: bool = False,
) -> Manifest:
    _check_jobs(jobs)
    tree = scan_tree(Path(workspace))
    results: dict[str, tuple[int, str]]

    if not incremental:
        if jobs == 1:
            results = dict(_ingest_one(store, scanned) for scanned in tree.files)
        else:
            def ingest_chunk(chunk: list[ScannedFile]) -> list[tuple[str, tuple[int, str]]]:
                return [_ingest_one(store, scanned) for scanned in chunk]

            with ThreadPoolExecutor(max_workers=jobs) as pool:
                results = {}
                for part in pool.map(
                    ingest_chunk, _split_chunks(tree.files, jobs)
                ):
                    results.update(part)
    else:
        if jobs == 1:
            results = dict(_hash_one(scanned) for scanned in tree.files)
        else:
            def hash_chunk(chunk: list[ScannedFile]) -> list[tuple[str, tuple[int, str]]]:
                return [_hash_one(scanned) for scanned in chunk]

            with ThreadPoolExecutor(max_workers=jobs) as pool:
                results = {}
                for part in pool.map(hash_chunk, _split_chunks(tree.files, jobs)):
                    results.update(part)
        missing: list[tuple[ScannedFile, str]] = []
        for scanned in tree.files:
            expected = results[scanned.path][1]
            if not store.has_blob(expected):
                missing.append((scanned, expected))
        if missing:
            if jobs == 1:
                for scanned, expected in missing:
                    _put_checked(store, scanned, expected)
            else:
                def put_chunk(chunk: list[tuple[ScannedFile, str]]) -> None:
                    for scanned, expected in chunk:
                        _put_checked(store, scanned, expected)

                with ThreadPoolExecutor(max_workers=jobs) as pool:
                    list(
                        pool.map(
                            put_chunk,
                            _split_chunks(missing, jobs),
                        )
                    )

    manifest = assemble_manifest(
        tree,
        results,
        run_id=run_id,
        attempt=attempt,
        created_at=created_at,
        root_label=root_label,
    )
    store.save_manifest(manifest)
    return manifest


def _write_restored_file(store: BlobStore, staging_str: str, entry: ManifestEntry) -> None:
    path = entry.path
    sha256 = entry.sha256
    size = entry.size
    mode = entry.mode
    if sha256 is None or size is None:
        raise ManifestError(f"file entry missing sha256/size: {path}")
    target = os.path.join(staging_str, *path.split("/"))
    data = store.read_verified(sha256, expected_size=size)
    # Staging is private and only swapped into the destination after every file is verified,
    # so writing the staging file directly (no per-file temp + replace) is safe and much faster
    # on Windows/NTFS; a failure removes the whole staging directory.
    with open(target, "wb") as handle:
        handle.write(data)
    if os.name == "posix":
        os.chmod(target, int(mode or "0644", 8))
    with open(target, "rb") as handle:
        written = handle.read()
    if len(written) != size or hashlib.sha256(written).hexdigest() != sha256:
        raise BlobCorruptError(f"restored file failed verification: {path} ({sha256})")


def restore_workspace(
    manifest: Manifest,
    store: BlobStore,
    dest: str | Path,
    *,
    jobs: int = 1,
) -> None:
    _check_jobs(jobs)
    # Re-validate even a directly constructed Manifest before touching the filesystem.
    manifest = Manifest.from_dict(manifest.to_dict())
    dest_path = Path(dest)
    if dest_path.exists():
        if not dest_path.is_dir() or any(dest_path.iterdir()):
            raise ManifestError("restore destination must not exist or be empty")

    # Preflight each unique blob so a corrupt/missing blob fails before any file is written.
    checked: dict[str, int] = {}
    for entry in manifest.entries:
        if entry.type == "file":
            assert entry.sha256 is not None and entry.size is not None
            if entry.sha256 not in checked:
                checked[entry.sha256] = entry.size
                store.verify(entry.sha256, expected_size=entry.size)

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    staging = dest_path.parent / f".{dest_path.name}.tmp-{uuid.uuid4().hex}"
    staging.mkdir()
    staging_str = str(staging)
    try:
        created_dirs: set[str] = {staging_str}
        for entry in manifest.entries:
            if entry.type == "dir":
                target = os.path.join(staging_str, *entry.path.split("/"))
                os.makedirs(target, exist_ok=True)
                created_dirs.add(target)
            else:
                parent_rel = entry.path.rpartition("/")[0]
                if parent_rel:
                    parent = os.path.join(staging_str, *parent_rel.split("/"))
                    if parent not in created_dirs:
                        os.makedirs(parent, exist_ok=True)
                        created_dirs.add(parent)

        file_entries = [entry for entry in manifest.entries if entry.type == "file"]
        if jobs == 1:
            for entry in file_entries:
                _write_restored_file(store, staging_str, entry)
        else:
            def write_chunk(chunk: list[ManifestEntry]) -> None:
                for entry in chunk:
                    _write_restored_file(store, staging_str, entry)

            with ThreadPoolExecutor(max_workers=jobs) as pool:
                list(pool.map(write_chunk, _split_chunks(file_entries, jobs)))

        for entry in manifest.entries:
            if entry.type == "symlink":
                os.symlink(entry.target, os.path.join(staging_str, *entry.path.split("/")))

        if dest_path.exists():
            dest_path.rmdir()
        # Windows can transiently deny renaming a freshly populated directory while an indexer
        # or antivirus scans the new files; retry briefly before treating it as a failure.
        last_error: PermissionError | None = None
        for attempt in range(10):
            try:
                os.replace(staging, dest_path)
                last_error = None
                break
            except PermissionError as exc:
                last_error = exc
                time.sleep(0.05 * (attempt + 1))
        if last_error is not None:
            raise last_error
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
