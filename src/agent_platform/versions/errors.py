"""Domain errors for the agent version registry (M5-T02)."""

from __future__ import annotations

from ..domain.errors import DomainError


class AgentNotFound(DomainError):
    code = "agent_not_found"
    http_status = 404


class AgentVersionNotFound(DomainError):
    code = "agent_version_not_found"
    http_status = 404


class VersionExists(DomainError):
    code = "version_exists"
    http_status = 409


class ToolReferenceUnknown(DomainError):
    code = "tool_reference_unknown"
    http_status = 422
