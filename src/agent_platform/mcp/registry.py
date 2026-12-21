"""MCP server/tool registry service (M4-T03).

Registration pins a server name/version/transport; discovery captures tool input/output JSON
schemas, stores them keyed by `(server_id, name, server.version)` with a canonical schema hash,
and is idempotent for identical schemas (a changed schema for the same version conflicts). Health
pings and discovery failures update the server health state honestly (`connected` / `unhealthy`).
"""

from __future__ import annotations

import re
import uuid
from typing import Any

from ..domain.clock import Clock, SystemClock
from ..domain.errors import (
    InvalidRequest,
    McpServerExists,
    McpServerNameExists,
    McpServerNotFound,
    McpServerUnavailable,
    ToolDefinitionExists,
    ToolVersionConflict,
)
from .contracts import (
    DiscoveredTool,
    McpServer,
    ServerHealth,
    ServerTransport,
    ToolDefinition,
)
from .schema import tool_schema_hash, validate_schema_capture

ENV_REF_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
VALID_TRANSPORTS = frozenset(transport.value for transport in ServerTransport)


class _UnavailableAdapter:
    """Default until the real MCP adapter is wired: never claims a server is healthy."""

    def ping(self, server: McpServer) -> bool:
        return False

    def discover_tools(self, server: McpServer) -> list[DiscoveredTool]:
        raise RuntimeError("no MCP adapter configured")


class McpRegistry:
    def __init__(
        self,
        repository: Any,
        *,
        adapter: Any = None,
        clock: Clock | None = None,
    ) -> None:
        self.repo = repository
        self.adapter = adapter if adapter is not None else _UnavailableAdapter()
        self.clock = clock or SystemClock()

    def register_server(
        self,
        *,
        name: str,
        transport: str,
        endpoint: str,
        version: str,
        env_refs: list[str] | None = None,
        description: str | None = None,
    ) -> McpServer:
        env_refs = list(env_refs or [])
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise InvalidRequest("name must be a non-empty string of at most 100 characters")
        if transport not in VALID_TRANSPORTS:
            raise InvalidRequest("transport must be 'stdio' or 'streamable_http'")
        if not isinstance(endpoint, str) or not endpoint.strip() or len(endpoint) > 1024:
            raise InvalidRequest(
                "endpoint must be a non-empty string of at most 1024 characters"
            )
        if not isinstance(version, str) or not version.strip() or len(version) > 64:
            raise InvalidRequest("version must be a non-empty string of at most 64 characters")
        if len(env_refs) > 64 or any(
            not isinstance(ref, str) or not ENV_REF_PATTERN.fullmatch(ref)
            for ref in env_refs
        ):
            raise InvalidRequest(
                "env_refs must contain environment variable names only (no values)"
            )
        if description is not None and (
            not isinstance(description, str) or len(description) > 500
        ):
            raise InvalidRequest("description must be a string of at most 500 characters")
        server = McpServer(
            id=str(uuid.uuid4()),
            name=name.strip(),
            transport=transport,
            endpoint=endpoint.strip(),
            version=version.strip(),
            env_refs=env_refs,
            description=description,
            health=ServerHealth.UNKNOWN.value,
            health_checked_at=None,
            created_at=self.clock.now(),
        )
        try:
            return self.repo.create_mcp_server(server)
        except McpServerNameExists as exc:
            raise McpServerExists(f"mcp server {server.name!r} already exists") from exc

    def list_servers(self) -> list[McpServer]:
        return self.repo.list_mcp_servers()

    def get_server(self, server_id: str) -> McpServer:
        server = self.repo.get_mcp_server(server_id)
        if server is None:
            raise McpServerNotFound(f"mcp server {server_id} not found")
        return server

    def ping_server(self, server_id: str) -> McpServer:
        server = self.get_server(server_id)
        checked_at = self.clock.now()
        try:
            healthy = bool(self.adapter.ping(server))
        except Exception:
            healthy = False
        health = ServerHealth.CONNECTED if healthy else ServerHealth.UNHEALTHY
        updated = self.repo.update_mcp_server_health(
            server.id, health.value, checked_at
        )
        if updated is None:
            raise McpServerNotFound(f"mcp server {server_id} not found")
        return updated

    def discover_server(self, server_id: str) -> list[ToolDefinition]:
        server = self.get_server(server_id)
        checked_at = self.clock.now()
        try:
            discovered = list(self.adapter.discover_tools(server))
        except Exception as exc:
            self.repo.update_mcp_server_health(
                server.id, ServerHealth.UNHEALTHY.value, checked_at
            )
            raise McpServerUnavailable(
                f"mcp server {server.name!r} is unavailable: {exc}"
            ) from exc

        prepared: list[tuple[str, dict[str, Any], dict[str, Any], str, str]] = []
        seen_names: set[str] = set()
        for item in discovered:
            if not isinstance(item, DiscoveredTool):
                raise InvalidRequest("discovery must return DiscoveredTool objects")
            name = item.name
            if not isinstance(name, str) or not name.strip() or len(name) > 100:
                raise InvalidRequest("discovered tool name must be a non-empty string")
            name = name.strip()
            if name in seen_names:
                raise InvalidRequest(f"duplicate tool {name!r} in discovery result")
            seen_names.add(name)
            input_schema = validate_schema_capture(
                item.input_schema, label=f"{name}.input_schema"
            )
            output_schema = validate_schema_capture(
                item.output_schema, label=f"{name}.output_schema"
            )
            risk_class = (
                item.risk_class
                if isinstance(item.risk_class, str) and item.risk_class
                else "unknown"
            )
            if len(risk_class) > 32:
                raise InvalidRequest("risk_class must be at most 32 characters")
            prepared.append(
                (
                    name,
                    input_schema,
                    output_schema,
                    tool_schema_hash(input_schema, output_schema),
                    risk_class,
                )
            )

        existing_by_name: dict[str, ToolDefinition] = {}
        for name, _input, _output, schema_hash, _risk in prepared:
            existing = self.repo.get_tool_definition(server.id, name, server.version)
            if existing is not None:
                if existing.schema_hash != schema_hash:
                    raise ToolVersionConflict(
                        f"tool {name}@{server.version} already exists with a different schema"
                    )
                existing_by_name[name] = existing

        results: list[ToolDefinition] = []
        for name, input_schema, output_schema, schema_hash, risk_class in prepared:
            existing = existing_by_name.get(name)
            if existing is not None:
                results.append(existing)
                continue
            candidate = ToolDefinition(
                id=str(uuid.uuid4()),
                server_id=server.id,
                name=name,
                version=server.version,
                input_schema=input_schema,
                output_schema=output_schema,
                schema_hash=schema_hash,
                risk_class=risk_class,
                created_at=self.clock.now(),
            )
            try:
                results.append(self.repo.create_tool_definition(candidate))
            except ToolDefinitionExists as exc:
                current = self.repo.get_tool_definition(server.id, name, server.version)
                if current is None or current.schema_hash != schema_hash:
                    raise ToolVersionConflict(
                        f"tool {name}@{server.version} already exists with a different schema"
                    ) from exc
                results.append(current)

        self.repo.update_mcp_server_health(
            server.id, ServerHealth.CONNECTED.value, checked_at
        )
        return results

    def list_tools(
        self, *, server: str | None = None, name: str | None = None
    ) -> list[ToolDefinition]:
        server_id: str | None = None
        if server:
            server_obj = self.repo.get_mcp_server(server)
            if server_obj is None:
                server_obj = self.repo.find_mcp_server_by_name(server)
            if server_obj is None:
                return []
            server_id = server_obj.id
        return self.repo.list_tool_definitions(server_id=server_id, name=name)
