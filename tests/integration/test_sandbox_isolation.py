"""Integration tests asserting sandbox isolation controls from `docker inspect` (M2-T03).

Requires a running Docker daemon and the `python:3.12-slim` image (pulled if missing).
"""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
import time
import uuid

import pytest

from agent_platform.sandbox.contract import Limits, SandboxSpec
from agent_platform.sandbox.docker import DockerSandboxRunner

pytestmark = pytest.mark.integration

IMAGE = "python:3.12-slim"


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


@pytest.fixture
def runner(docker_bin, tmp_path):
    return DockerSandboxRunner(docker_bin=docker_bin, store_dir=tmp_path / "store")


def spec_for(run_id: str, command: list[str], **limits_over) -> SandboxSpec:
    return SandboxSpec(
        run_id=run_id,
        attempt=1,
        attempt_token=f"{run_id}:1",
        image=IMAGE,
        command=command,
        limits=Limits(**limits_over),
    )


def inspect_container(docker_bin: str, name: str) -> dict | None:
    proc = subprocess.run(
        [docker_bin, "inspect", name], capture_output=True, text=True, encoding="utf-8"
    )
    if proc.returncode != 0:
        return None
    data = json.loads(proc.stdout)
    return data[0] if data else None


def wait_for_container(docker_bin: str, name: str, timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        info = inspect_container(docker_bin, name)
        if info is not None and info.get("State", {}).get("Running") is True:
            return info
        time.sleep(0.1)
    raise AssertionError(f"container {name} did not appear within {timeout}s")


def test_isolation_controls_asserted_via_docker_inspect(docker_bin, runner):
    run_id = str(uuid.uuid4())
    name = f"ap-sbx-{run_id}-1"
    spec = spec_for(
        run_id,
        ["python", "-c", "import time; time.sleep(20)"],
        wall_seconds=30,
        memory_mb=64,
        cpus=0.5,
        pids=64,
        output_bytes=1024,
    )
    box: dict = {}

    def execute():
        box["result"] = runner.run(spec)

    thread = threading.Thread(target=execute)
    thread.start()
    try:
        info = wait_for_container(docker_bin, name)
        config = info["Config"]
        host = info["HostConfig"]

        assert config["User"] == "10001:10001"
        assert config["WorkingDir"] == "/work"
        assert config["Labels"]["agent-platform.run_id"] == run_id
        assert config["Labels"]["agent-platform.attempt"] == "1"
        assert host["CapDrop"] == ["ALL"]
        assert host["Privileged"] is False
        assert any(
            opt.startswith("no-new-privileges") for opt in (host.get("SecurityOpt") or [])
        )
        assert host["ReadonlyRootfs"] is True
        assert host["NetworkMode"] == "none"
        assert host["PidsLimit"] == 64
        assert host["Memory"] == 64 * 1024 * 1024
        assert host["MemorySwap"] == 64 * 1024 * 1024
        assert host["NanoCpus"] == 500_000_000
        assert not (host.get("Devices") or [])
        assert not (host.get("PortBindings") or {})
        mounts = info.get("Mounts") or []
        assert all("docker.sock" not in str(m) for m in mounts)
        work_mounts = [m for m in mounts if m.get("Destination") == "/work"]
        assert len(work_mounts) == 1
        assert len(mounts) == 1  # the per-attempt workspace is the only host path exposed
        assert work_mounts[0]["Type"] == "bind"
        assert work_mounts[0]["RW"] is True
        assert "ws-" in work_mounts[0]["Source"]
        assert "/work" not in (host.get("Tmpfs") or {})
        assert info["State"]["Running"] is True
    finally:
        subprocess.run([docker_bin, "kill", name], capture_output=True)
        thread.join(timeout=20)
        assert not thread.is_alive()
        subprocess.run([docker_bin, "rm", "-f", name], capture_output=True)


def test_agent_runs_as_uid_10001_and_writes_only_workspace(runner):
    workspace_cmd = [
        "python",
        "-c",
        (
            "import os, pathlib; "
            "assert os.getuid() == 10001, os.getuid(); "
            "p = pathlib.Path('/work/out.txt'); p.write_text('ok'); "
            "assert p.read_text() == 'ok'; print('ok')"
        ),
    ]
    ok = runner.run(spec_for(str(uuid.uuid4()), workspace_cmd))
    assert ok.error is None
    assert ok.exit_code == 0

    rootfs_cmd = ["python", "-c", "open('/etc/should_fail', 'w').write('x')"]
    denied = runner.run(spec_for(str(uuid.uuid4()), rootfs_cmd))
    assert denied.error is None
    assert denied.exit_code != 0


def test_network_none_blocks_outbound_connection(runner):
    cmd = [
        "python",
        "-c",
        (
            "import socket; s = socket.socket(); s.settimeout(1); "
            "s.connect(('1.1.1.1', 80))"
        ),
    ]
    result = runner.run(spec_for(str(uuid.uuid4()), cmd))
    assert result.error is None
    assert result.exit_code != 0
