"""Workspace snapshot and fail-closed restore (M2-T07)."""

from __future__ import annotations

import hashlib
import os
import shutil
import uuid
from pathlib import Path

from .blobs import BlobCorruptError, BlobStore
from .manifest import Manifest, ManifestError, build_manifest


def snapshot_workspace(
    workspace: str | Path,
    store: BlobStore,
    *,
    run_id: str,
    attempt: int,
    created_at: str,
    root_label: str = "/work",
) -> Manifest:
    root = Path(workspace)
    manifest = build_manifest(
        root,
        run_id=run_id,
        attempt=attempt,
        created_at=created_at,
        root_label=root_label,
    )
    for entry in manifest.entries:
        if entry.type != "file":
            continue
        digest = store.put_file(root / entry.path)
        if digest != entry.sha256:
            raise ManifestError(f"workspace changed during snapshot: {entry.path}")
    store.save_manifest(manifest)
    return manifest


def restore_workspace(manifest: Manifest, store: BlobStore, dest: str | Path) -> None:
    # Re-validate even a directly constructed Manifest before touching the filesystem.
    manifest = Manifest.from_dict(manifest.to_dict())
    dest_path = Path(dest)
    if dest_path.exists():
        if not dest_path.is_dir() or any(dest_path.iterdir()):
            raise ManifestError("restore destination must not exist or be empty")

    # Preflight every blob so a corrupt/missing blob fails before any file is written.
    for entry in manifest.entries:
        if entry.type == "file":
            store.verify(entry.sha256, expected_size=entry.size)

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    staging = dest_path.parent / f".{dest_path.name}.tmp-{uuid.uuid4().hex}"
    staging.mkdir()
    try:
        for entry in manifest.entries:
            target = staging / entry.path
            if entry.type == "dir":
                target.mkdir(parents=True, exist_ok=True)
            elif entry.type == "symlink":
                target.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(entry.target, target)
            elif entry.type == "file":
                target.parent.mkdir(parents=True, exist_ok=True)
                data = store.read_verified(entry.sha256, expected_size=entry.size)
                tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
                try:
                    with tmp.open("wb") as handle:
                        handle.write(data)
                    os.replace(tmp, target)
                finally:
                    if tmp.exists():
                        tmp.unlink(missing_ok=True)
                os.chmod(target, int(entry.mode or "0644", 8))
                written = target.read_bytes()
                if (
                    len(written) != entry.size
                    or hashlib.sha256(written).hexdigest() != entry.sha256
                ):
                    raise BlobCorruptError(
                        f"restored file failed verification: {entry.path} ({entry.sha256})"
                    )
        if dest_path.exists():
            dest_path.rmdir()
        os.replace(staging, dest_path)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
