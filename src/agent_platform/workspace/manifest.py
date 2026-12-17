"""Workspace manifest schema v1 (M2-T06).

A manifest is a deterministic, canonical JSON document describing a workspace tree:
sorted relative entries, file content hashes/sizes/modes, directory entries and symlink targets
that must stay inside the workspace root. Unknown schema versions and malformed or escaping
entries fail closed with `ManifestError`.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
_MODE_RE = re.compile(r"^[0-7]{3,4}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
_ENTRY_TYPES = ("file", "dir", "symlink")
_STAT_KEYS = (
    "files",
    "dirs",
    "symlinks",
    "total_bytes",
    "unique_blobs",
    "unique_bytes",
    "dedup_ratio",
)


class ManifestError(ValueError):
    """Malformed, unsupported or unsafe workspace manifest."""


@dataclass(frozen=True)
class ManifestEntry:
    path: str
    type: str
    size: int | None = None
    mode: str | None = None
    sha256: str | None = None
    target: str | None = None


@dataclass(frozen=True)
class ManifestStats:
    files: int = 0
    dirs: int = 0
    symlinks: int = 0
    total_bytes: int = 0
    unique_blobs: int = 0
    unique_bytes: int = 0
    dedup_ratio: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {key: getattr(self, key) for key in _STAT_KEYS}


@dataclass(frozen=True)
class Manifest:
    schema_version: int
    run_id: str
    attempt: int
    created_at: str
    root: str
    entries: list[ManifestEntry]
    stats: ManifestStats

    def to_dict(self) -> dict[str, Any]:
        serialized_entries: list[dict[str, Any]] = []
        for entry in self.entries:
            item: dict[str, Any] = {"path": entry.path, "type": entry.type}
            if entry.type == "file":
                item["size"] = entry.size
                item["mode"] = entry.mode
                item["sha256"] = entry.sha256
            elif entry.type == "symlink":
                item["target"] = entry.target
            serialized_entries.append(item)
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "attempt": self.attempt,
            "created_at": self.created_at,
            "root": self.root,
            "entries": serialized_entries,
            "stats": self.stats.to_dict(),
        }

    def to_bytes(self) -> bytes:
        payload = json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return payload.encode("utf-8") + b"\n"

    @classmethod
    def from_bytes(cls, data: bytes | str) -> Manifest:
        if isinstance(data, bytes):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ManifestError("manifest is not valid UTF-8") from exc
        else:
            text = data
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ManifestError(f"manifest is not valid JSON: {exc}") from exc
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, data: Any) -> Manifest:
        if not isinstance(data, dict):
            raise ManifestError("manifest must be a JSON object")
        version = data.get("schema_version")
        if isinstance(version, bool) or not isinstance(version, int) or version != SCHEMA_VERSION:
            raise ManifestError(f"unsupported manifest schema_version: {version!r}")
        for field_name in ("run_id", "attempt", "created_at", "root", "entries", "stats"):
            if field_name not in data:
                raise ManifestError(f"manifest missing field: {field_name}")
        run_id = data["run_id"]
        if not isinstance(run_id, str) or not run_id:
            raise ManifestError("run_id must be a non-empty string")
        attempt = data["attempt"]
        if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
            raise ManifestError("attempt must be an integer >= 1")
        created_at = data["created_at"]
        if not isinstance(created_at, str) or not created_at:
            raise ManifestError("created_at must be a non-empty string")
        root = data["root"]
        if not isinstance(root, str) or not root:
            raise ManifestError("root must be a non-empty string")

        raw_entries = data["entries"]
        if not isinstance(raw_entries, list):
            raise ManifestError("entries must be a list")
        entries = [_parse_entry(item) for item in raw_entries]
        paths = [entry.path for entry in entries]
        if len(set(paths)) != len(paths):
            raise ManifestError("duplicate manifest entry path")
        if paths != sorted(paths, key=lambda value: value.encode("utf-8")):
            raise ManifestError("manifest entries must be sorted by path")

        stats = _parse_stats(data["stats"])
        return cls(
            schema_version=version,
            run_id=run_id,
            attempt=attempt,
            created_at=created_at,
            root=root,
            entries=entries,
            stats=stats,
        )


def _validate_entry_path(path: Any) -> str:
    if not isinstance(path, str) or not path:
        raise ManifestError("entry path must be a non-empty string")
    if (
        path.startswith("/")
        or "\\" in path
        or "\x00" in path
        or _DRIVE_RE.match(path)
        or path.endswith("/")
    ):
        raise ManifestError(f"unsafe entry path: {path!r}")
    if any(segment in ("", ".", "..") for segment in path.split("/")):
        raise ManifestError(f"unsafe entry path: {path!r}")
    return path


def _validate_symlink_target(entry_path: str, target: Any) -> str:
    if not isinstance(target, str) or not target:
        raise ManifestError("symlink target must be a non-empty string")
    if (
        target.startswith("/")
        or "\\" in target
        or "\x00" in target
        or _DRIVE_RE.match(target)
    ):
        raise ManifestError(f"unsafe symlink target for {entry_path!r}")
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(entry_path), target))
    if resolved in (".", "..") or resolved.startswith("../") or resolved.startswith("/"):
        raise ManifestError(f"symlink target escapes workspace root: {entry_path!r}")
    return target


def _parse_entry(item: Any) -> ManifestEntry:
    if not isinstance(item, dict):
        raise ManifestError("manifest entry must be an object")
    path = _validate_entry_path(item.get("path"))
    entry_type = item.get("type")
    if entry_type not in _ENTRY_TYPES:
        raise ManifestError(f"unsupported entry type: {entry_type!r}")
    if entry_type == "file":
        size = item.get("size")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ManifestError(f"invalid file size for {path!r}")
        mode = item.get("mode")
        if (
            not isinstance(mode, str)
            or not _MODE_RE.match(mode)
            or int(mode, 8) > 0o7777
        ):
            raise ManifestError(f"invalid file mode for {path!r}")
        sha256 = item.get("sha256")
        if not isinstance(sha256, str) or not _SHA_RE.match(sha256):
            raise ManifestError(f"invalid file sha256 for {path!r}")
        return ManifestEntry(path=path, type="file", size=size, mode=mode, sha256=sha256)
    if entry_type == "symlink":
        target = _validate_symlink_target(path, item.get("target"))
        return ManifestEntry(path=path, type="symlink", target=target)
    return ManifestEntry(path=path, type="dir")


def _parse_stats(raw: Any) -> ManifestStats:
    if not isinstance(raw, dict):
        raise ManifestError("stats must be an object")
    for key in _STAT_KEYS:
        if key not in raw:
            raise ManifestError(f"stats missing field: {key}")
    for key in _STAT_KEYS[:-1]:
        value = raw[key]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ManifestError(f"stats.{key} must be a non-negative integer")
    ratio = raw["dedup_ratio"]
    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)) or not (0.0 <= ratio <= 1.0):
        raise ManifestError("stats.dedup_ratio must be between 0 and 1")
    return ManifestStats(
        files=raw["files"],
        dirs=raw["dirs"],
        symlinks=raw["symlinks"],
        total_bytes=raw["total_bytes"],
        unique_blobs=raw["unique_blobs"],
        unique_bytes=raw["unique_bytes"],
        dedup_ratio=float(ratio),
    )


@dataclass(frozen=True)
class ScannedFile:
    path: str
    abs_path: Path
    mode: str


@dataclass(frozen=True)
class TreeScan:
    other_entries: list[ManifestEntry]
    files: list[ScannedFile]


def hash_file(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def scan_tree(root: str | Path) -> TreeScan:
    root_path = Path(root)
    if not root_path.is_dir():
        raise ManifestError(f"workspace root is not a directory: {root_path}")
    other_entries: list[ManifestEntry] = []
    files: list[ScannedFile] = []

    def visit(directory: Path, prefix: str) -> None:
        with os.scandir(directory) as iterator:
            items = sorted(iterator, key=lambda item: item.name.encode("utf-8"))
        for item in items:
            rel = f"{prefix}/{item.name}" if prefix else item.name
            if item.is_symlink():
                target = _validate_symlink_target(rel, os.readlink(item.path))
                other_entries.append(ManifestEntry(path=rel, type="symlink", target=target))
            elif item.is_dir(follow_symlinks=False):
                other_entries.append(ManifestEntry(path=rel, type="dir"))
                visit(Path(item.path), rel)
            elif item.is_file(follow_symlinks=False):
                mode_bits = stat.S_IMODE(item.stat(follow_symlinks=False).st_mode) & 0o7777
                files.append(
                    ScannedFile(
                        path=rel,
                        abs_path=Path(item.path),
                        mode=f"{mode_bits:04o}",
                    )
                )
            else:
                raise ManifestError(f"unsupported workspace entry type: {rel!r}")

    visit(root_path, "")
    return TreeScan(other_entries=other_entries, files=files)


def assemble_manifest(
    tree: TreeScan,
    file_results: dict[str, tuple[int, str]],
    *,
    run_id: str,
    attempt: int,
    created_at: str,
    root_label: str = "/work",
) -> Manifest:
    entries = list(tree.other_entries)
    file_hashes: dict[str, int] = {}
    for scanned in tree.files:
        if scanned.path not in file_results:
            raise ManifestError(f"missing file result while building manifest: {scanned.path}")
        size, digest = file_results[scanned.path]
        entries.append(
            ManifestEntry(
                path=scanned.path,
                type="file",
                size=size,
                mode=scanned.mode,
                sha256=digest,
            )
        )
        file_hashes[digest] = size
    entries.sort(key=lambda entry: entry.path.encode("utf-8"))
    files = sum(1 for entry in entries if entry.type == "file")
    dirs = sum(1 for entry in entries if entry.type == "dir")
    symlinks = sum(1 for entry in entries if entry.type == "symlink")
    total_bytes = sum(entry.size or 0 for entry in entries if entry.type == "file")
    unique_blobs = len(file_hashes)
    unique_bytes = sum(file_hashes.values())
    dedup_ratio = round(1 - unique_blobs / files, 6) if files > 0 else 0.0
    stats = ManifestStats(
        files=files,
        dirs=dirs,
        symlinks=symlinks,
        total_bytes=total_bytes,
        unique_blobs=unique_blobs,
        unique_bytes=unique_bytes,
        dedup_ratio=dedup_ratio,
    )
    return Manifest(
        schema_version=SCHEMA_VERSION,
        run_id=run_id,
        attempt=attempt,
        created_at=created_at,
        root=root_label,
        entries=entries,
        stats=stats,
    )


def build_manifest(
    root: str | Path,
    *,
    run_id: str,
    attempt: int,
    created_at: str,
    root_label: str = "/work",
) -> Manifest:
    tree = scan_tree(root)
    results = {scanned.path: hash_file(scanned.abs_path) for scanned in tree.files}
    return assemble_manifest(
        tree,
        results,
        run_id=run_id,
        attempt=attempt,
        created_at=created_at,
        root_label=root_label,
    )
