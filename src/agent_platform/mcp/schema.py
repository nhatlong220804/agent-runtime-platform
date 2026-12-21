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


def _matches_json_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def validate_arguments(
    arguments: Any, schema: dict[str, Any], *, path: str = "arguments"
) -> Any:
    """Validate tool arguments against the captured JSON-Schema subset (M4-T05)."""
    if not isinstance(schema, dict):
        raise InvalidRequest(f"{path}: schema is not an object")
    expected_type = schema.get("type")
    if expected_type is not None:
        types = [expected_type] if isinstance(expected_type, str) else expected_type
        if not isinstance(types, list) or not any(
            isinstance(item, str) and _matches_json_type(arguments, item) for item in types
        ):
            raise InvalidRequest(f"{path}: expected type {expected_type!r}")
    if "enum" in schema:
        options = schema["enum"]
        if isinstance(options, list) and arguments not in options:
            raise InvalidRequest(f"{path}: value is not in enum")
    if isinstance(arguments, str):
        if "minLength" in schema and len(arguments) < schema["minLength"]:
            raise InvalidRequest(f"{path}: shorter than minLength")
        if "maxLength" in schema and len(arguments) > schema["maxLength"]:
            raise InvalidRequest(f"{path}: longer than maxLength")
    if isinstance(arguments, (int, float)) and not isinstance(arguments, bool):
        if "minimum" in schema and arguments < schema["minimum"]:
            raise InvalidRequest(f"{path}: below minimum")
        if "maximum" in schema and arguments > schema["maximum"]:
            raise InvalidRequest(f"{path}: above maximum")
    if isinstance(arguments, dict):
        required = schema.get("required", [])
        if isinstance(required, list):
            for key in required:
                if key not in arguments:
                    raise InvalidRequest(f"{path}.{key}: required field missing")
        properties = schema.get("properties") or {}
        additional = schema.get("additionalProperties", True)
        for key, value in arguments.items():
            if key in properties:
                validate_arguments(value, properties[key], path=f"{path}.{key}")
            elif additional is False:
                raise InvalidRequest(f"{path}.{key}: additional property not allowed")
            elif isinstance(additional, dict):
                validate_arguments(value, additional, path=f"{path}.{key}")
    if isinstance(arguments, list) and "items" in schema:
        items = schema["items"]
        if isinstance(items, dict):
            for index, value in enumerate(arguments):
                validate_arguments(value, items, path=f"{path}[{index}]")
        elif isinstance(items, list):
            for index, (value, item_schema) in enumerate(
                zip(arguments, items, strict=False)
            ):
                validate_arguments(value, item_schema, path=f"{path}[{index}]")
    return arguments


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
