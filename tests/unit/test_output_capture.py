from __future__ import annotations

import io

from agent_platform.sandbox.outputs import capture_stream


def test_capture_under_limit_stores_all_bytes(tmp_path):
    dest = tmp_path / "stdout.txt"
    with dest.open("wb") as sink:
        info = capture_stream(io.BytesIO(b"hello"), sink, limit=10)
    assert dest.read_bytes() == b"hello"
    assert info.total_bytes == 5
    assert info.stored_bytes == 5
    assert info.truncated is False


def test_capture_exact_limit_is_not_truncated(tmp_path):
    dest = tmp_path / "stdout.txt"
    with dest.open("wb") as sink:
        info = capture_stream(io.BytesIO(b"0123456789"), sink, limit=10)
    assert dest.read_bytes() == b"0123456789"
    assert info.truncated is False


def test_capture_over_limit_stores_prefix_and_drains_rest(tmp_path):
    dest = tmp_path / "stdout.txt"
    payload = b"0123456789" + b"x" * 100_000
    with dest.open("wb") as sink:
        info = capture_stream(io.BytesIO(payload), sink, limit=10)
    assert dest.read_bytes() == b"0123456789"
    assert info.total_bytes == len(payload)
    assert info.stored_bytes == 10
    assert info.truncated is True


def test_capture_zero_bytes_is_truncated_when_input_exists(tmp_path):
    dest = tmp_path / "stdout.txt"
    with dest.open("wb") as sink:
        info = capture_stream(io.BytesIO(b"x"), sink, limit=0)
    assert dest.read_bytes() == b""
    assert info.truncated is True
