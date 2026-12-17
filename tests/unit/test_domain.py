from __future__ import annotations

import pytest

from agent_platform.domain.errors import InvalidRequest, InvalidTransition
from agent_platform.domain.fingerprint import canonical_json, request_fingerprint
from agent_platform.domain.models import validate_create_request
from agent_platform.domain.retry import compute_backoff, deadline_for, is_past_deadline
from agent_platform.domain.status import (
    ALLOWED_TRANSITIONS,
    RunStatus,
    can_transition,
    ensure_transition,
    is_terminal,
)

TERMINAL = {RunStatus.SUCCEEDED, RunStatus.FAILED, RunStatus.TIMED_OUT, RunStatus.CANCELLED}


def test_every_legal_transition_is_allowed():
    for src, targets in ALLOWED_TRANSITIONS.items():
        for dst in targets:
            assert can_transition(src, dst), (src, dst)


def test_terminal_statuses_have_no_outgoing_transitions():
    for terminal in TERMINAL:
        assert ALLOWED_TRANSITIONS[terminal] == frozenset()
        for dst in RunStatus:
            assert not can_transition(terminal, dst)


def test_blocked_is_reserved_in_m1():
    assert ALLOWED_TRANSITIONS[RunStatus.BLOCKED] == frozenset()
    for src in RunStatus:
        assert not can_transition(src, RunStatus.BLOCKED)


def test_illegal_transition_raises_with_details():
    with pytest.raises(InvalidTransition) as exc:
        ensure_transition(RunStatus.SUCCEEDED, RunStatus.RUNNING)
    assert exc.value.code == "invalid_transition"
    assert exc.value.http_status == 409
    assert exc.value.from_status == "succeeded"
    assert exc.value.to_status == "running"


def test_is_terminal_matches_terminal_set():
    for status in RunStatus:
        assert is_terminal(status) == (status in TERMINAL)


def test_validation_accepts_boundaries():
    validate_create_request(
        agent_name="a" * 100,
        agent_version="v" * 64,
        input={"message": "hi"},
        timeout_seconds=1,
        max_attempts=1,
        idempotency_key="k" * 8,
        max_input_bytes=16_384,
    )
    validate_create_request(
        agent_name="a",
        agent_version="v",
        input={"message": "hi"},
        timeout_seconds=3600,
        max_attempts=10,
        idempotency_key="k" * 128,
        max_input_bytes=16_384,
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"agent_name": ""},
        {"agent_name": "a" * 101},
        {"agent_version": ""},
        {"agent_version": "v" * 65},
        {"idempotency_key": "short"},
        {"idempotency_key": "k" * 129},
        {"timeout_seconds": 0},
        {"timeout_seconds": 3601},
        {"max_attempts": 0},
        {"max_attempts": 11},
        {"input": ["not", "an", "object"]},
        {"input": {"message": "x" * 20_000}},
    ],
)
def test_validation_rejects_out_of_bounds(overrides):
    kwargs = dict(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
        timeout_seconds=30,
        max_attempts=3,
        idempotency_key="abcdefgh",
        max_input_bytes=16_384,
    )
    kwargs.update(overrides)
    with pytest.raises(InvalidRequest):
        validate_create_request(**kwargs)


def test_backoff_is_exponential_and_capped():
    assert [compute_backoff(a, 1.0, 60.0) for a in (1, 2, 3, 4)] == [1.0, 2.0, 4.0, 8.0]
    assert compute_backoff(10, 1.0, 60.0) == 60.0
    with pytest.raises(ValueError):
        compute_backoff(0, 1.0, 60.0)


def test_deadline_math():
    from datetime import UTC, datetime, timedelta

    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert deadline_for(now, 30) == now + timedelta(seconds=30)
    assert not is_past_deadline(now, deadline_for(now, 30))
    assert is_past_deadline(now + timedelta(seconds=31), deadline_for(now, 30))


def test_canonical_json_is_key_order_independent():
    assert canonical_json({"b": 1, "a": [2, 3]}) == canonical_json({"a": [2, 3], "b": 1})
    assert canonical_json({"a": 1}) == '{"a":1}'


def test_fingerprint_changes_with_any_semantic_field():
    base = dict(
        agent_name="echo",
        agent_version="0.1.0",
        input={"message": "hi"},
        timeout_seconds=30,
        max_attempts=3,
    )
    fp = request_fingerprint(**base)
    assert len(fp) == 64
    for key, value in [
        ("agent_name", "echo2"),
        ("agent_version", "0.2.0"),
        ("input", {"message": "bye"}),
        ("timeout_seconds", 31),
        ("max_attempts", 4),
    ]:
        changed = dict(base, **{key: value})
        assert request_fingerprint(**changed) != fp, key
    # key order inside input does not matter
    reordered = dict(base, input={"work_seconds": 0.0, "message": "hi"})
    reordered2 = dict(base, input={"message": "hi", "work_seconds": 0.0})
    assert request_fingerprint(**reordered) == request_fingerprint(**reordered2)


def test_fake_clock_sleep_advances_virtual_time():
    from agent_platform.domain.clock import FakeClock

    clock = FakeClock()
    start = clock.now()
    clock.sleep(2.5)
    assert (clock.now() - start).total_seconds() == 2.5
