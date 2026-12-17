"""Integration tests for the SIGTERM -> grace -> SIGKILL timeout path (M2-T05)."""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid

import pytest

from agent_platform.sandbox.contract import Limits, SandboxSpec
from agent_platform.sandbox.docker import DockerSandboxRunner

pytestmark = pytest.mark.integration

IMAGE = "python:3.12-slim"

GRACEFUL_SCRIPT = (
    "import signal, sys, time\n"
    "def on_term(signum, frame):\n"
    "    print('sigterm', flush=True)\n"
    "    sys.exit(143)\n"
    "signal.signal(signal.SIGTERM, on_term)\n"
    "print('ready', flush=True)\n"
    "time.sleep(30)\n"
)

TRAP_IGNORE_SCRIPT = (
    "import signal, time\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "print('ready', flush=True)\n"
    "time.sleep(30)\n"
)


@pytest.fixture(scope="session")
def docker_bin() -> str:
    path = shutil.which("docker")
    if path is None:
        pytest.skip("docker CLI not on PATH")
    result = subprocess.run([path, "image", "inspect", IMAGE], capture_output=True)
    if result.returncode != 0:
        pulled = subprocess.run([path, "pull", IMAGE], capture_output=True, timeout=300)
        if pulled.returncode != 0:
            pytest.skip(f"cannot pull {IMAGE}: {pulled.stderr.decode()[-300:]}")
    return path


def spec_for(command: list[str], wall_seconds: int = 1) -> SandboxSpec:
    run_id = str(uuid.uuid4())
    return SandboxSpec(
        run_id=run_id,
        attempt=1,
        attempt_token=f"{run_id}:1",
        image=IMAGE,
        command=command,
        limits=Limits(wall_seconds=wall_seconds, memory_mb=128, output_bytes=4096),
    )


def test_timeout_sends_sigterm_and_graceful_agent_exits_before_grace(tmp_path, docker_bin):
    runner = DockerSandboxRunner(
        docker_bin=docker_bin, store_dir=tmp_path / "store", grace_seconds=5.0
    )
    started = time.monotonic()
    result = runner.run(spec_for(["python", "-c", GRACEFUL_SCRIPT], wall_seconds=1))
    elapsed = time.monotonic() - started
    assert result.error is None
    assert result.timed_out is True
    assert result.exit_code == 143  # SIGTERM handler ran; did not wait for grace expiry
    assert elapsed < 4.0
    assert (tmp_path / "store" / result.stdout_ref).read_bytes() == b"ready\nsigterm\n"


def test_timeout_kills_container_after_grace_when_sigterm_is_ignored(tmp_path, docker_bin):
    runner = DockerSandboxRunner(
        docker_bin=docker_bin, store_dir=tmp_path / "store", grace_seconds=1.0
    )
    spec = spec_for(["python", "-c", TRAP_IGNORE_SCRIPT], wall_seconds=1)
    started = time.monotonic()
    result = runner.run(spec)
    elapsed = time.monotonic() - started
    assert result.error is None
    assert result.timed_out is True
    assert result.exit_code == 137  # SIGKILL after the grace period
    assert elapsed >= 1.7  # wall (1s) + grace (1s), minus small measurement slack
    assert elapsed < 15.0
    assert (tmp_path / "store" / result.stdout_ref).read_bytes() == b"ready\n"

    inspect = subprocess.run(
        [docker_bin, "inspect", f"ap-sbx-{spec.run_id}-1"],
        capture_output=True,
        text=True,
    )
    assert inspect.returncode != 0  # container cleaned up
