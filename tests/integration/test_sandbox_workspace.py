"""Integration tests for sandbox workspace restore/snapshot (M2-T13)."""

from __future__ import annotations

import shutil
import subprocess
import uuid

import pytest

from agent_platform.sandbox.contract import Limits, SandboxSpec
from agent_platform.sandbox.docker import DockerSandboxRunner
from agent_platform.workspace import BlobStore, restore_workspace, snapshot_workspace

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


def test_workspace_restored_before_and_snapshotted_after(runner, docker_bin, tmp_path):
    store = BlobStore(tmp_path / "store")
    src = tmp_path / "seed-workspace"
    (src / "sub").mkdir(parents=True)
    (src / "in.txt").write_text("hello workspace")
    (src / "sub" / "nested.txt").write_text("nested")
    snapshot_workspace(
        src,
        store,
        run_id="seed-run",
        attempt=1,
        created_at="2026-12-20T00:00:00Z",
    )
    ref_in = "manifests/seed-run/1.json"
    run_id = str(uuid.uuid4())
    spec = SandboxSpec(
        run_id=run_id,
        attempt=1,
        attempt_token=f"{run_id}:1",
        image=IMAGE,
        command=[
            "python",
            "-c",
            (
                "from pathlib import Path; "
                "assert Path('/work/in.txt').read_text() == 'hello workspace'; "
                "assert Path('/work/sub/nested.txt').read_text() == 'nested'; "
                "Path('/work/out.txt').write_text(Path('/work/in.txt').read_text().upper()); "
                "Path('/work/new.txt').write_text('created in sandbox')"
            ),
        ],
        workspace_in=ref_in,
        limits=Limits(wall_seconds=30),
    )
    result = runner.run(spec)
    assert result.error is None
    assert result.exit_code == 0
    assert result.workspace_out == f"manifests/{run_id}/1.json"

    manifest = store.load_manifest(run_id, 1)
    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert (dest / "in.txt").read_text() == "hello workspace"
    assert (dest / "sub" / "nested.txt").read_text() == "nested"
    assert (dest / "out.txt").read_text() == "HELLO WORKSPACE"
    assert (dest / "new.txt").read_text() == "created in sandbox"

    leftover = list((tmp_path / "store" / "tmp").glob("ws-*"))
    assert leftover == []  # per-attempt host workspace cleaned up


def test_workspace_in_outside_store_rejected(runner, tmp_path):
    run_id = str(uuid.uuid4())
    spec = SandboxSpec(
        run_id=run_id,
        attempt=1,
        attempt_token=f"{run_id}:1",
        image=IMAGE,
        command=["python", "-c", "print('should not run')"],
        workspace_in="../outside.json",
    )
    result = runner.run(spec)
    assert result.error == "sandbox_failed"
    assert result.exit_code is None
    assert list((tmp_path / "store" / "tmp").glob("ws-*")) == []


def test_escaping_symlink_from_sandbox_fails_snapshot(runner):
    run_id = str(uuid.uuid4())
    spec = SandboxSpec(
        run_id=run_id,
        attempt=1,
        attempt_token=f"{run_id}:1",
        image=IMAGE,
        command=["python", "-c", "import os; os.symlink('../../etc/passwd', '/work/escape')"],
        limits=Limits(wall_seconds=30),
    )
    result = runner.run(spec)
    assert result.error == "sandbox_failed"
    assert result.workspace_out is None
