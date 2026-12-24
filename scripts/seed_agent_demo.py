#!/usr/bin/env python3
"""Seed the M7 demo tool server, tool definitions and allow policy rules.

Idempotent: registers `agent-platform-demo-tools` (stdio MCP server) if missing, pings it,
discovers its tools (`search_policy`, `query_sql`) and creates an allow policy rule for each
tool scope that has no enabled rule yet. Prints a JSON summary.

Run inside the worker image so the stdio endpoint resolves to the same Python environment:

    docker compose exec worker python scripts/seed_agent_demo.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent_platform.config import Settings  # noqa: E402
from agent_platform.db.repository import (  # noqa: E402
    SqlRepository,
    make_engine,
    make_session_factory,
)
from agent_platform.domain.clock import SystemClock  # noqa: E402
from agent_platform.domain.errors import McpServerExists  # noqa: E402
from agent_platform.mcp.adapters.stdio import StdioMcpAdapter  # noqa: E402
from agent_platform.mcp.registry import McpRegistry  # noqa: E402
from agent_platform.policy.service import PolicyService  # noqa: E402

SERVER_NAME = "agent-platform-demo-tools"
SERVER_VERSION = "1.1.0"
DEFAULT_ENDPOINT = "python -m agent_platform.mcp.demo_server"


def seed(settings: Settings, *, endpoint: str, version: str) -> dict[str, Any]:
    engine = make_engine(settings.database_url)
    try:
        repo = SqlRepository(make_session_factory(engine))
        clock = SystemClock()
        adapter = StdioMcpAdapter()
        registry = McpRegistry(repo, adapter=adapter, clock=clock)
        policy = PolicyService(repo, clock=clock)

        server = next(
            (item for item in repo.list_mcp_servers() if item.name == SERVER_NAME), None
        )
        created_server = False
        if server is None:
            try:
                server = registry.register_server(
                    name=SERVER_NAME,
                    transport="stdio",
                    endpoint=endpoint,
                    version=version,
                    env_refs=[],
                    description=(
                        "Deterministic read-only demo tools for the transparent LLM agent "
                        "(policy search + read-only demo ledger query)."
                    ),
                )
                created_server = True
            except McpServerExists:
                server = next(
                    item
                    for item in repo.list_mcp_servers()
                    if item.name == SERVER_NAME
                )
        assert server is not None
        healthy = registry.ping_server(server.id).health == "connected"
        tools = registry.discover_server(server.id)
        rules: list[dict[str, Any]] = []
        for tool in tools:
            existing = repo.list_policy_rules(enabled=True, tool_name=tool.name)
            if existing:
                rules.append(
                    {
                        "tool_name": tool.name,
                        "action": "kept",
                        "rule_ids": [rule.id for rule in existing],
                    }
                )
                continue
            rule = policy.create_rule(
                tool_name=tool.name,
                tool_version=None,
                effect="allow",
                conditions={},
                priority=10,
                enabled=True,
                actor="seed_agent_demo",
            )
            rules.append(
                {
                    "tool_name": tool.name,
                    "action": "created",
                    "rule_ids": [rule.id],
                }
            )
        return {
            "server": {
                "id": server.id,
                "name": server.name,
                "version": server.version,
                "endpoint": server.endpoint,
                "created": created_server,
                "healthy": healthy,
            },
            "tools": [
                {
                    "name": tool.name,
                    "version": tool.version,
                    "risk_class": tool.risk_class,
                    "schema_hash": tool.schema_hash,
                }
                for tool in tools
            ],
            "policy_rules": rules,
        }
    finally:
        engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--version", default=SERVER_VERSION)
    args = parser.parse_args(argv)
    summary = seed(Settings.from_env(), endpoint=args.endpoint, version=args.version)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
