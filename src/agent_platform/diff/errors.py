"""Diff domain errors (M5)."""

from __future__ import annotations

from ..domain.errors import DomainError


class DiffNotFound(DomainError):
    code = "diff_not_found"
    http_status = 404
