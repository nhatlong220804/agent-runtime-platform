"""Immutable agent version registry service (M5-T02).

A version pins model, a content-addressed prompt reference, M4 tool definitions
(`name` + `version`), runtime settings and a canonical `config_hash`. Creating the same
agent/version again conflicts (409 `version_exists`); changing a config means creating a
new version. Prompt text is never stored here - only `sha256:<64 hex>` over the text.
"""

from __future__ import annotations

import copy
import json
import re
import uuid
from typing import Any

from ..domain.clock import Clock, SystemClock
from ..domain.errors import AgentVersionConflict, InvalidRequest
from .contracts import AgentVersion, prompt_ref_for_text, version_config_hash
from .errors import (
    AgentNotFound,
    AgentVersionNotFound,
    ToolReferenceUnknown,
    VersionExists,
)

PROMPT_REF_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$")
MAX_TOOLS = 64
MAX_SETTINGS_BYTES = 16_384
_TOOL_KEYS = frozenset({"name", "version"})


class VersionService:
    def __init__(self, repository: Any, clock: Clock | None = None) -> None:
        self.repo = repository
        self.clock = clock or SystemClock()

    # -- validation -------------------------------------------------------

    def _validate_name(self, value: Any, *, label: str, max_length: int) -> str:
        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value.strip()) > max_length
        ):
            raise InvalidRequest(
                f"{label} must be a non-empty string of at most {max_length} characters"
            )
        return value.strip()

    def _validate_prompt_ref(self, value: Any) -> str:
        if (
            not isinstance(value, str)
            or len(value) > 512
            or not PROMPT_REF_PATTERN.fullmatch(value)
        ):
            raise InvalidRequest(
                "prompt_ref must be a content-addressed reference 'sha256:<64 lowercase hex>'"
            )
        return value

    def _validate_tools(self, value: Any) -> list[dict[str, str]]:
        if not isinstance(value, list) or len(value) > MAX_TOOLS:
            raise InvalidRequest(
                f"tools must be a list of at most {MAX_TOOLS} tool references"
            )
        normalized: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for item in value:
            if not isinstance(item, dict) or set(item) != _TOOL_KEYS:
                raise InvalidRequest(
                    "each tool reference must be an object with exactly name and version"
                )
            name = self._validate_name(item["name"], label="tool name", max_length=100)
            tool_version = self._validate_name(
                item["version"], label="tool version", max_length=64
            )
            key = (name, tool_version)
            if key in seen:
                raise InvalidRequest(f"duplicate tool reference {name}@{tool_version}")
            seen.add(key)
            normalized.append({"name": name, "version": tool_version})
        normalized.sort(key=lambda tool: (tool["name"], tool["version"]))
        for tool in normalized:
            if self.repo.find_tool_definition(tool["name"], tool["version"]) is None:
                raise ToolReferenceUnknown(
                    f"tool {tool['name']}@{tool['version']} is not a registered tool definition"
                )
        return normalized

    def _validate_settings(self, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise InvalidRequest("settings must be a JSON object")
        try:
            encoded = json.dumps(
                value,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise InvalidRequest(f"settings must be JSON-serializable: {exc}") from exc
        if len(encoded) > MAX_SETTINGS_BYTES:
            raise InvalidRequest(
                f"settings must be at most {MAX_SETTINGS_BYTES} bytes of canonical JSON"
            )
        normalized = json.loads(encoded)
        if not isinstance(normalized, dict):
            raise InvalidRequest("settings must be a JSON object")
        return normalized

    # -- commands / queries ----------------------------------------------

    def create_version(
        self,
        *,
        agent_name: Any,
        version: Any,
        model: Any,
        prompt_ref: Any,
        tools: Any,
        settings: Any,
    ) -> AgentVersion:
        agent_name = self._validate_name(agent_name, label="agent name", max_length=100)
        version = self._validate_name(version, label="version", max_length=64)
        model = self._validate_name(model, label="model", max_length=100)
        prompt_ref = self._validate_prompt_ref(prompt_ref)
        validated_tools = self._validate_tools(copy.deepcopy(tools))
        validated_settings = self._validate_settings(copy.deepcopy(settings))

        config_hash = version_config_hash(
            version=version,
            model=model,
            prompt_ref=prompt_ref,
            tools=validated_tools,
            settings=validated_settings,
        )
        now = self.clock.now()
        agent = self.repo.ensure_agent(agent_name, now)
        candidate = AgentVersion(
            id=str(uuid.uuid4()),
            agent_id=agent.id,
            agent_name=agent.name,
            version=version,
            model=model,
            prompt_ref=prompt_ref,
            tools=validated_tools,
            settings=validated_settings,
            config_hash=config_hash,
            created_at=now,
        )
        try:
            return self.repo.create_agent_version(candidate)
        except AgentVersionConflict as exc:
            raise VersionExists(
                f"agent {agent.name!r} version {version!r} already exists"
            ) from exc

    def list_versions(self, agent_name: Any) -> list[AgentVersion]:
        name = self._validate_name(agent_name, label="agent name", max_length=100)
        agent = self.repo.get_agent_by_name(name)
        if agent is None:
            raise AgentNotFound(f"agent {name!r} not found")
        return self.repo.list_agent_versions(agent.id)

    def get_version(self, version_id: Any) -> AgentVersion:
        try:
            normalized = str(uuid.UUID(str(version_id)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise AgentVersionNotFound(f"agent version {version_id} not found") from exc
        version = self.repo.get_agent_version(normalized)
        if version is None:
            raise AgentVersionNotFound(f"agent version {normalized} not found")
        return version


__all__ = ["PROMPT_REF_PATTERN", "VersionService", "prompt_ref_for_text"]
