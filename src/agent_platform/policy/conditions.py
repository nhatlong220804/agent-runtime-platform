"""Deterministic policy rule condition matching (M4-T07).

Supported condition keys (all optional; every present predicate must hold; unknown keys or
malformed values are policy errors that fail closed):

- ``risk_class``: str or non-empty list[str]; matches the tool definition risk class.
- ``arg_keys``: non-empty list[str]; every named top-level argument key must be present.
- ``arg_equals``: non-empty object; each named argument must be deep-JSON-equal to the value.
- ``arg_max_length``: non-empty object of str -> int >= 0; each named argument must be a string
  of at most that many characters.

Condition values are literal data and are never evaluated as code.
"""

from __future__ import annotations

import json
from typing import Any

SUPPORTED_CONDITION_KEYS = frozenset(
    {"risk_class", "arg_keys", "arg_equals", "arg_max_length"}
)


class PolicyEvaluationError(ValueError):
    """Raised when a policy rule cannot be evaluated deterministically; callers fail closed."""


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _validate_json_value(value: Any) -> None:
    try:
        _canonical_json(value)
    except (TypeError, ValueError) as exc:
        raise PolicyEvaluationError(
            "condition values must be finite JSON values"
        ) from exc


def validate_conditions(conditions: Any) -> dict[str, Any]:
    """Validate the supported condition subset; raise PolicyEvaluationError when malformed."""
    if not isinstance(conditions, dict):
        raise PolicyEvaluationError("conditions must be an object")
    for key in conditions:
        if key not in SUPPORTED_CONDITION_KEYS:
            raise PolicyEvaluationError(f"unsupported condition: {key!r}")

    if "risk_class" in conditions:
        expected = conditions["risk_class"]
        if isinstance(expected, str):
            if not expected.strip():
                raise PolicyEvaluationError("risk_class must not be blank")
        elif isinstance(expected, list):
            if not expected or any(
                not isinstance(item, str) or not item.strip() for item in expected
            ):
                raise PolicyEvaluationError(
                    "risk_class list must contain non-blank strings"
                )
        else:
            raise PolicyEvaluationError("risk_class must be a string or list of strings")

    if "arg_keys" in conditions:
        keys = conditions["arg_keys"]
        if not isinstance(keys, list) or not keys or any(
            not isinstance(key, str) or not key for key in keys
        ):
            raise PolicyEvaluationError("arg_keys must be a non-empty list of strings")

    if "arg_equals" in conditions:
        expected_values = conditions["arg_equals"]
        if not isinstance(expected_values, dict) or not expected_values:
            raise PolicyEvaluationError("arg_equals must be a non-empty object")
        for key, expected in expected_values.items():
            if not isinstance(key, str) or not key:
                raise PolicyEvaluationError("arg_equals keys must be non-empty strings")
            _validate_json_value(expected)

    if "arg_max_length" in conditions:
        limits = conditions["arg_max_length"]
        if not isinstance(limits, dict) or not limits:
            raise PolicyEvaluationError("arg_max_length must be a non-empty object")
        for key, limit in limits.items():
            if not isinstance(key, str) or not key:
                raise PolicyEvaluationError(
                    "arg_max_length keys must be non-empty strings"
                )
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
                raise PolicyEvaluationError(
                    "arg_max_length values must be integers >= 0"
                )
    return conditions


def _json_equal(left: Any, right: Any) -> bool:
    try:
        return _canonical_json(left) == _canonical_json(right)
    except (TypeError, ValueError):
        return False


def conditions_match(
    conditions: dict[str, Any],
    *,
    arguments: dict[str, Any] | None = None,
    risk_class: str | None = None,
) -> bool:
    """Return True only when every present condition predicate matches the call context."""
    validate_conditions(conditions)

    if "risk_class" in conditions:
        expected = conditions["risk_class"]
        allowed = [expected] if isinstance(expected, str) else expected
        if not isinstance(risk_class, str) or risk_class not in allowed:
            return False

    if "arg_keys" in conditions and (
        not isinstance(arguments, dict)
        or any(key not in arguments for key in conditions["arg_keys"])
    ):
        return False

    if "arg_equals" in conditions:
        if not isinstance(arguments, dict):
            return False
        for key, expected in conditions["arg_equals"].items():
            if key not in arguments or not _json_equal(arguments[key], expected):
                return False

    if "arg_max_length" in conditions:
        if not isinstance(arguments, dict):
            return False
        for key, limit in conditions["arg_max_length"].items():
            value = arguments.get(key)
            if not isinstance(value, str) or len(value) > limit:
                return False

    return True


__all__ = [
    "PolicyEvaluationError",
    "SUPPORTED_CONDITION_KEYS",
    "conditions_match",
    "validate_conditions",
]
