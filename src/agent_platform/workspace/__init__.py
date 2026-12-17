"""Workspace manifest + content-addressed store (M2)."""

from .manifest import (
    SCHEMA_VERSION,
    Manifest,
    ManifestEntry,
    ManifestError,
    ManifestStats,
    build_manifest,
)

__all__ = [
    "SCHEMA_VERSION",
    "Manifest",
    "ManifestEntry",
    "ManifestError",
    "ManifestStats",
    "build_manifest",
]
