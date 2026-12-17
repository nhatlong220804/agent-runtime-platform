from __future__ import annotations

import pytest

from agent_platform.sandbox.contract import (
    EgressPolicy,
    Limits,
    SandboxResult,
    SandboxSpec,
)


def spec(**over):
    payload = dict(
        run_id="run-1",
        attempt=1,
        attempt_token="run-1:1",
        image="python:3.12-slim@sha256:" + "a" * 64,
        command=["python", "-c", "print('ok')"],
    )
    payload.update(over)
    return SandboxSpec(**payload)


def test_limits_defaults_match_design():
    limits = Limits()
    assert limits.wall_seconds == 60
    assert limits.memory_mb == 512
    assert limits.cpus == 1.0
    assert limits.pids == 128
    assert limits.output_bytes == 64 * 1024


@pytest.mark.parametrize(
    "kwargs",
    [
        {"wall_seconds": 0},
        {"wall_seconds": 3601},
        {"memory_mb": 0},
        {"cpus": 0},
        {"cpus": -0.5},
        {"pids": 0},
        {"output_bytes": 0},
    ],
)
def test_limits_reject_out_of_range_values(kwargs):
    with pytest.raises(ValueError):
        Limits(**kwargs)


def test_spec_defaults_only_allow_egress_none():
    s = spec()
    assert s.limits == Limits()
    assert s.workspace_in is None
    assert s.secret_refs == []
    assert s.egress is EgressPolicy.NONE


@pytest.mark.parametrize(
    "over",
    [
        {"run_id": ""},
        {"attempt": 0},
        {"attempt_token": ""},
        {"image": ""},
        {"image": "python:latest"},
        {"command": []},
        {"command": ["ok", ""]},
        {"egress": "open"},
    ],
)
def test_spec_rejects_invalid_values(over):
    with pytest.raises(ValueError):
        spec(**over)


def test_spec_requires_pinned_or_tagged_non_latest_image_and_accepts_explicit_tag():
    s = spec(image="python:3.12-slim", egress=EgressPolicy.NONE)
    assert s.image == "python:3.12-slim"


def test_result_defaults_are_safe():
    result = SandboxResult()
    assert result.exit_code is None
    assert result.timed_out is False
    assert result.oom_killed is False
    assert result.duration_ms == 0
    assert result.stdout_ref == ""
    assert result.stderr_ref == ""
    assert result.stdout_truncated is False
    assert result.stderr_truncated is False
    assert result.workspace_out is None
    assert result.error is None
