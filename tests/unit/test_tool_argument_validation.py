from __future__ import annotations

import pytest

from agent_platform.domain.errors import InvalidRequest
from agent_platform.mcp.schema import validate_arguments

SEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": 10},
        "k": {"type": "integer", "minimum": 1, "maximum": 5},
        "filters": {
            "type": "array",
            "items": {"type": "string", "enum": ["a", "b"]},
        },
        "nested": {
            "type": "object",
            "properties": {"flag": {"type": "boolean"}},
            "required": ["flag"],
            "additionalProperties": False,
        },
    },
    "required": ["query"],
    "additionalProperties": False,
}


def test_validate_arguments_accepts_valid_subset_and_nested_values():
    args = {
        "query": "late fee",
        "k": 2,
        "filters": ["a", "b"],
        "nested": {"flag": True},
    }
    assert validate_arguments(args, SEARCH_SCHEMA) == args


def test_validate_arguments_rejects_malformed_arguments():
    cases = [
        "not-an-object",
        [],
        {},  # missing required query
        {"query": "late fee", "extra": 1},  # additionalProperties false
        {"query": 1},
        {"query": ""},
        {"query": "x" * 11},
        {"query": "ok", "k": True},  # bool is not an integer
        {"query": "ok", "k": 1.5},
        {"query": "ok", "k": 0},
        {"query": "ok", "filters": ["c"]},
        {"query": "ok", "filters": "a"},
        {"query": "ok", "nested": {}},
        {"query": "ok", "nested": {"flag": "yes"}},
    ]
    for bad in cases:
        with pytest.raises(InvalidRequest):
            validate_arguments(bad, SEARCH_SCHEMA)


def test_validate_arguments_handles_numbers_null_and_empty_schema():
    schema = {
        "type": "object",
        "properties": {
            "ratio": {"type": "number"},
            "nothing": {"type": "null"},
            "any": {},
        },
    }
    assert validate_arguments({"ratio": 1, "nothing": None, "any": [1]}, schema)
    with pytest.raises(InvalidRequest):
        validate_arguments({"ratio": "1"}, schema)
    with pytest.raises(InvalidRequest):
        validate_arguments({"nothing": 0}, schema)
    assert validate_arguments({"free": True}, {}) == {"free": True}
