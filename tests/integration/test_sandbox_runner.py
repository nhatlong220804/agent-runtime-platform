"""Integration tests for the real Docker sandbox runner and worker mapping.

Requires a running Docker daemon and the `python:3.12-slim` image (pulled if missing).
Marked `integration`; skipped when the docker CLI is not on PATH.
"""

from __future__ import annotations

import shutil
import subprocess
import time
import uuid

import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.domain.status import RunStatus
from agent_platform.sandbox.contract import Limits, SandboxSpec
from agent_platform.sandbox.docker import DockerSandboxRunner
from agent_platform.service.runs import RunService
from agent_platform.worker.sandbox_runner import SandboxTaskRunner
from agent_platform.worker.worker import Worker
from agent_platform.workspace import BlobStore, restore_workspace

pytestmark = pytest.mark.integration

IMAGE = "python:3.12-slim"
MISSING_IMAGE = "agent-platform-missing-image:0000"
# Touch one byte per 4 KiB page of a 256 MiB anonymous mapping under a 32 MiB cgroup limit: the
# kernel OOM-kills the process on page fault (exit 137, OOMKilled=true). This avoids the Python
# allocation MemoryError (exit 1) and /dev/shm tmpfs ENOSPC (exit 1) failure modes seen with a
# Python bytearray loop and `dd` to /dev/shm on some hosts.
OOM_COMMAND = [
    "python",
    "-c",
    "import mmap\n"
    "m = mmap.mmap(-1, 256 * 1024 * 1024)\n"
    "for i in range(0, 256 * 1024 * 1024, 4096):\n"
    "    m[i] = 1",
]


@pytest.fixture(scope="session")
def docker_bin() -> str:
    path = shutil.which("docker")
    if path is None:
        pytest.skip("docker CLI not on PATH")
    result = subprocess.run([path, "image", "inspect", IMAGE], capture_output=True)
    if result.returncode != 0:
        pulled = subprocess.run(
            [path, "pull", IMAGE], capture_output=True, timeout=300
        )
        if pulled.returncode != 0:
            pytest.skip(f"cannot pull {IMAGE}: {pulled.stderr.decode()[-300:]}")
    return path


@pytest.fixture
def runner(docker_bin, tmp_path):
    return DockerSandboxRunner(docker_bin=docker_bin, store_dir=tmp_path / "store")


def make_spec(run_id: str | None = None, command=None, **limits_over) -> SandboxSpec:
    return SandboxSpec(
        run_id=run_id or str(uuid.uuid4()),
        attempt=1,
        attempt_token=f"{run_id or 'x'}:1",
        image=IMAGE,
        command=command or ["python", "-c", "print('ok')"],
        limits=Limits(**limits_over),
    )


def test_success_result_facts(runner):
    result = runner.run(make_spec(command=["python", "-c", "print('ok')"]))
    assert result.error is None
    assert result.exit_code == 0
    assert result.timed_out is False
    assert result.oom_killed is False
    assert result.duration_ms >= 0


def test_nonzero_exit_facts(runner):
    result = runner.run(make_spec(command=["python", "-c", "import sys; sys.exit(7)"]))
    assert result.error is None
    assert result.exit_code == 7
    assert result.timed_out is False
    assert result.oom_killed is False


def test_timeout_facts_and_container_is_removed(runner, docker_bin):
    run_id = str(uuid.uuid4())
    started = time.monotonic()
    result = runner.run(
        make_spec(
            run_id=run_id,
            command=["python", "-c", "import time; time.sleep(30)"],
            wall_seconds=1,
        )
    )
    elapsed = time.monotonic() - started
    assert result.error is None
    assert result.timed_out is True
    assert result.oom_killed is False
    assert elapsed < 20

    inspect = subprocess.run(
        [docker_bin, "inspect", f"ap-sbx-{run_id}-1"],
        capture_output=True,
        text=True,
    )
    assert inspect.returncode != 0  # container cleaned up


def oom_result(runner: DockerSandboxRunner, attempts: int = 3):
    """Run the OOM fixture, retrying the known cgroup-v2 daemon flag race.

    Docker on cgroup v2 can exit the OOM-killed container with 137 while
    ``State.OOMKilled`` is still false (moby/moby#41929; see BUG-021). Only that
    exact shape is retried; any other result is returned as-is.
    """
    result = None
    for _ in range(attempts):
        result = runner.run(make_spec(command=OOM_COMMAND, memory_mb=32))
        if result.error is None and result.exit_code == 137 and not result.oom_killed:
            continue
        return result
    return result


def test_oom_facts(runner):
    result = oom_result(runner)
    assert result.error is None
    assert result.oom_killed is True, result
    assert result.timed_out is False
    assert result.exit_code != 0


def test_output_capture_bounded_and_truncation_flag(tmp_path, docker_bin):
    store_dir = tmp_path / "store"
    runner = DockerSandboxRunner(docker_bin=docker_bin, store_dir=store_dir)
    run_id = str(uuid.uuid4())
    spec = SandboxSpec(
        run_id=run_id,
        attempt=1,
        attempt_token=f"{run_id}:1",
        image=IMAGE,
        command=[
            "python",
            "-c",
            "import sys; sys.stdout.write('A' * 5000); sys.stderr.write('B' * 3000)",
        ],
        limits=Limits(wall_seconds=10, output_bytes=100),
    )
    result = runner.run(spec)
    assert result.error is None
    assert result.exit_code == 0
    assert result.stdout_truncated is True
    assert result.stderr_truncated is True
    assert result.stdout_ref == f"outputs/{run_id}/1/stdout.txt"
    assert result.stderr_ref == f"outputs/{run_id}/1/stderr.txt"
    assert (store_dir / result.stdout_ref).read_bytes() == b"A" * 100
    assert (store_dir / result.stderr_ref).read_bytes() == b"B" * 100

    small = SandboxSpec(
        run_id=str(uuid.uuid4()),
        attempt=1,
        attempt_token="small:1",
        image=IMAGE,
        command=["python", "-c", "import sys; sys.stdout.write('hi'); sys.stderr.write('oops')"],
        limits=Limits(wall_seconds=10, output_bytes=100),
    )
    small_result = runner.run(small)
    assert small_result.exit_code == 0
    assert small_result.stdout_truncated is False
    assert small_result.stderr_truncated is False
    assert (store_dir / small_result.stdout_ref).read_bytes() == b"hi"
    assert (store_dir / small_result.stderr_ref).read_bytes() == b"oops"


def test_large_output_is_drained_when_capped(tmp_path, docker_bin):
    runner = DockerSandboxRunner(docker_bin=docker_bin, store_dir=tmp_path / "store")
    run_id = str(uuid.uuid4())
    spec = SandboxSpec(
        run_id=run_id,
        attempt=1,
        attempt_token=f"{run_id}:1",
        image=IMAGE,
        command=["python", "-c", "import sys; sys.stdout.write('x' * 2_000_000)"],
        limits=Limits(wall_seconds=15, output_bytes=1024),
    )
    result = runner.run(spec)
    assert result.error is None
    assert result.exit_code == 0
    assert result.stdout_truncated is True
    assert (tmp_path / "store" / result.stdout_ref).stat().st_size == 1024


def test_missing_image_facts(runner):
    spec = make_spec()
    spec = SandboxSpec(
        run_id=spec.run_id,
        attempt=1,
        attempt_token=spec.attempt_token,
        image=MISSING_IMAGE,
        command=["true"],
    )
    result = runner.run(spec)
    assert result.error == "image_missing"
    assert result.exit_code is None


@pytest.fixture
def env(tmp_path):
    settings = Settings(
        run_default_timeout_seconds=10,
        run_retry_base_seconds=1.0,
        run_retry_cap_seconds=60.0,
    )
    clock = FakeClock()
    repo = InMemoryRepository()
    service = RunService(repo, clock, settings)
    return {
        "settings": settings,
        "clock": clock,
        "repo": repo,
        "service": service,
        "store_dir": tmp_path / "store",
    }


def create_run(env, command, timeout_seconds=10, image=IMAGE):
    return env["service"].create_run(
        agent_name="sandbox",
        agent_version="0.1.0",
        input={"image": image, "command": command},
        idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
        timeout_seconds=timeout_seconds,
        max_attempts=3,
    ).run


def process(env, run_id, docker_bin, limits_factory=None):
    task = SandboxTaskRunner(
        DockerSandboxRunner(docker_bin=docker_bin, store_dir=env["store_dir"]),
        limits_factory=limits_factory,
    )
    worker = Worker(env["repo"], env["clock"], env["settings"], runner=task)
    return worker.process_run(run_id)


def event_types(env, run_id):
    events, _ = env["repo"].list_events(run_id, limit=100)
    return [e.type for e in events]


def test_worker_success_maps_to_succeeded_once(env, docker_bin):
    run = create_run(env, ["python", "-c", "print('ok')"])
    outcome = process(env, run.id, docker_bin)
    assert outcome.outcome == "succeeded"
    final = env["repo"].get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.output["exit_code"] == 0
    types = event_types(env, run.id)
    assert types.count("run.succeeded") == 1
    assert types[-1] == "run.succeeded"


def test_worker_nonzero_exit_maps_to_failed_once(env, docker_bin):
    run = create_run(env, ["python", "-c", "import sys; sys.exit(3)"])
    outcome = process(env, run.id, docker_bin)
    assert outcome.outcome == "failed"
    final = env["repo"].get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "sandbox_exit_nonzero"
    types = event_types(env, run.id)
    assert types.count("run.failed") == 1
    assert types.count("run.retry_scheduled") == 0


def test_worker_timeout_maps_to_timed_out_once(env, docker_bin):
    run = create_run(env, ["python", "-c", "import time; time.sleep(30)"], timeout_seconds=1)
    outcome = process(env, run.id, docker_bin)
    assert outcome.outcome == "timed_out"
    final = env["repo"].get_run(run.id)
    assert final.status == RunStatus.TIMED_OUT
    assert final.error_code == "runner_timeout"
    types = event_types(env, run.id)
    assert types.count("run.timed_out") == 1
    assert types.count("run.failed") == 0


def test_worker_oom_maps_to_failed_sandbox_oom_once(env, docker_bin):
    for _ in range(3):
        run = create_run(env, OOM_COMMAND)
        outcome = process(
            env,
            run.id,
            docker_bin,
            limits_factory=lambda r: Limits(wall_seconds=r.timeout_seconds, memory_mb=32),
        )
        final = env["repo"].get_run(run.id)
        flaked = (
            outcome.outcome == "failed"
            and final.error_code == "sandbox_exit_nonzero"
            and final.output.get("exit_code") == 137
        )
        if not flaked:
            break
    assert outcome.outcome == "failed"
    assert final.status == RunStatus.FAILED
    assert final.error_code == "sandbox_oom", (final.error_code, final.error_message)
    types = event_types(env, run.id)
    assert types.count("run.failed") == 1
    assert types.count("run.timed_out") == 0


def test_worker_missing_image_maps_to_failed_once(env, docker_bin):
    run = create_run(env, ["true"], image=MISSING_IMAGE)
    outcome = process(env, run.id, docker_bin)
    assert outcome.outcome == "failed"
    final = env["repo"].get_run(run.id)
    assert final.status == RunStatus.FAILED
    assert final.error_code == "sandbox_image_missing"
    types = event_types(env, run.id)
    assert types.count("run.failed") == 1
    assert types.count("run.retry_scheduled") == 0


def test_runner_config_sandbox_uses_docker_and_stores_workspace_manifest(
    env, docker_bin, tmp_path
):
    settings = Settings(
        runner="sandbox",
        store_dir=str(tmp_path / "sandbox-store"),
        run_default_timeout_seconds=15,
        run_retry_base_seconds=1.0,
        run_retry_cap_seconds=60.0,
    )
    repo = InMemoryRepository()
    clock = FakeClock()
    service = RunService(repo, clock, settings)
    run = service.create_run(
        agent_name="sandbox",
        agent_version="0.1.0",
        input={
            "image": IMAGE,
            "command": [
                "python",
                "-c",
                "from pathlib import Path; Path('/work/result.txt').write_text('42')",
            ],
        },
        idempotency_key=f"key-{uuid.uuid4().hex[:12]}",
        timeout_seconds=15,
        max_attempts=2,
    ).run
    worker = Worker(repo, clock, settings)  # runner=None -> chosen from settings.runner
    outcome = worker.process_run(run.id)
    assert outcome.outcome == "succeeded"
    final = repo.get_run(run.id)
    assert final.status == RunStatus.SUCCEEDED
    assert final.output["exit_code"] == 0
    assert final.output["workspace_out"] == f"manifests/{run.id}/1.json"

    store = BlobStore(tmp_path / "sandbox-store")
    manifest = store.load_manifest(run.id, 1)
    dest = tmp_path / "restored"
    restore_workspace(manifest, store, dest)
    assert (dest / "result.txt").read_text() == "42"
