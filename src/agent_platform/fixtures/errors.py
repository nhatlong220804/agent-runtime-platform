"""Domain errors for fixture sets (M5-T03)."""

from __future__ import annotations

from ..domain.errors import DomainError


class FixtureSetNotFound(DomainError):
    code = "fixture_set_not_found"
    http_status = 404
