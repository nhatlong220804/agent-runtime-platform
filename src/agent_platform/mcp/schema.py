"""JSON-schema capture validation and deterministic schema hashing (M4-T03)."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from ..domain.errors import InvalidRequest

JSON_SCHEMA_TYPES: frozenset[str] = frozenset(
    {"object", "array", "string", "number", "integer", "boolean", "null"}
)
MAX_SCHEMA_DEPTH = 16


def validate_schema_capture(
    schema: Any, *, label: str = "schema", _depth: int = 0
) -> dict[str, Any]:
    """Validate the JSON Schema subset captured from an MCP tool definition.

    The registry stores schemas as typed JSON objects; malformed captures are rejected before
    anything is persisted so discovery stays all-or-nothing.
    """
    if _depth > MAX_SCHEMA_DEPTH:
        raise InvalidRequest(f"{label} exceeds maximum schema depth")
    if not isinstance(schema, dict):
        raise InvalidRequest(f"{label} must be a JSON object")
    if "type" in schema:
        schema_type = schema["type"]
        if isinstance(schema_type, str):
            if schema_type not in JSON_SCHEMA_TYPES:
                raise InvalidRequest(f"{label}.type is not a supported JSON type")
        elif isinstance(schema_type, list):
            if not schema_type or any(
                not isinstance(item, str) or item not in JSON_SCHEMA_TYPES
                for item in schema_type
            ):
                raise InvalidRequest(f"{label}.type list contains an unsupported JSON type")
        else:
            raise InvalidRequest(f"{label}.type must be a string or list of strings")
    if "properties" in schema:
        properties = schema["properties"]
        if not isinstance(properties, dict):
            raise InvalidRequest(f"{label}.properties must be an object")
        for key, value in properties.items():
            if not isinstance(key, str) or not key:
                raise InvalidRequest(f"{label}.properties keys must be non-empty strings")
            validate_schema_capture(
                value, label=f"{label}.properties.{key}", _depth=_depth + 1
            )
    if "required" in schema:
        required = schema["required"]
        if not isinstance(required, list) or any(
            not isinstance(item, str) or not item for item in required
        ):
            raise InvalidRequest(f"{label}.required must be a list of non-empty strings")
    if "items" in schema:
        items = schema["items"]
        if isinstance(items, dict):
            validate_schema_capture(items, label=f"{label}.items", _depth=_depth + 1)
        elif isinstance(items, list):
            for index, item in enumerate(items):
                validate_schema_capture(
                    item, label=f"{label}.items[{index}]", _depth=_depth + 1
                )
        else:
            raise InvalidRequest(f"{label}.items must be an object or list of objects")
    return schema


def tool_schema_hash(
    input_schema: dict[str, Any], output_schema: dict[str, Any]
) -> str:
    """Canonical SHA-256 over both captured schemas; key order does not change the hash."""
    canonical = json.dumps(
        {"input_schema": input_schema, "output_schema": output_schema},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
