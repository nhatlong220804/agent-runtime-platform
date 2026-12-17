"""Docker CLI sandbox runner (M2).

Runs one container per attempt and returns facts: exit code, timeout, OOM kill, bounded
stdout/stderr refs and infra error. Only the worker maps those facts onto the M1 run lifecycle.
The container runs as uid 10001 with --cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs
/work, network none, pids/cpu/memory limits (M2-T03), drained/capped output capture (T04), and
SIGTERM -> grace -> SIGKILL timeout handling (T05).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, BinaryIO

from .contract import SandboxResult, SandboxSpec
from .outputs import OutputStore

_DOCKER_TIMEOUT_SECONDS = 15.0
_READER_JOIN_SECONDS = 10.0


def _is_daemon_error(text: str) -> bool:
    lowered = text.lower()
    return any(
        needle in lowered
        for needle in (
            "cannot connect to the docker daemon",
            "error during connect",
            "is the docker daemon running",
            "failed to connect to the docker api",
        )
    )


class DockerSandboxRunner:
    def __init__(
        self,
        docker_bin: str = "docker",
        store_dir: str | Path | None = None,
        grace_seconds: float = 5.0,
    ) -> None:
        if grace_seconds < 0:
            raise ValueError("grace_seconds must be >= 0")
        self.docker_bin = docker_bin
        root = store_dir if store_dir is not None else os.environ.get("STORE_DIR", "store")
        self.outputs = OutputStore(root)
        self.grace_seconds = grace_seconds

    def run(self, spec: SandboxSpec) -> SandboxResult:
        started = time.monotonic()
        name = self._container_name(spec)

        probe = self._exec(["image", "inspect", spec.image])
        if probe is None:
            return self._result(started, error="daemon_unavailable")
        if probe.returncode != 0:
            stderr = probe.stderr or ""
            if _is_daemon_error(stderr):
                return self._result(started, error="daemon_unavailable")
            if "no such image" in stderr.lower() or "not found" in stderr.lower():
                return self._result(started, error="image_missing")
            return self._result(started, error="sandbox_failed")

        # Remove a leftover container from a crashed earlier run with the same name.
        self._cleanup(name)

        workspace_opts = (
            "rw,noexec,nosuid,nodev,"
            f"size={spec.limits.memory_mb}m,uid=10001,gid=10001,mode=1777"
        )
        command = [
            self.docker_bin,
            "run",
            "--name",
            name,
            "--label",
            f"agent-platform.run_id={spec.run_id}",
            "--label",
            f"agent-platform.attempt={spec.attempt}",
            "--network",
            "none",
            "--user",
            "10001:10001",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--read-only",
            "--pids-limit",
            str(spec.limits.pids),
            "--memory",
            f"{spec.limits.memory_mb}m",
            "--memory-swap",
            f"{spec.limits.memory_mb}m",
            "--cpus",
            str(spec.limits.cpus),
            "--workdir",
            "/work",
            "--tmpfs",
            f"/work:{workspace_opts}",
            "--env",
            "HOME=/work",
            "--env",
            "TMPDIR=/work",
            "--env",
            "PYTHONDONTWRITEBYTECODE=1",
            spec.image,
            *spec.command,
        ]
        try:
            proc = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError:
            return self._result(started, error="daemon_unavailable")

        captures: dict[str, tuple[str, bool]] = {}
        threads: list[threading.Thread] = []

        def reader(stream_name: str, stream: BinaryIO | None) -> None:
            try:
                if stream is not None:
                    captures[stream_name] = self.outputs.capture(
                        spec.run_id,
                        spec.attempt,
                        stream_name,
                        stream,
                        spec.limits.output_bytes,
                    )
            except Exception:
                if stream is not None:
                    try:
                        while stream.read(65536):
                            pass
                    except Exception:
                        pass
                captures[stream_name] = ("", False)

        for stream_name, stream in (("stdout", proc.stdout), ("stderr", proc.stderr)):
            thread = threading.Thread(target=reader, args=(stream_name, stream), daemon=True)
            thread.start()
            threads.append(thread)

        timed_out = False
        try:
            proc.wait(timeout=spec.limits.wall_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._terminate(name)
            try:
                proc.wait(timeout=max(5.0, self.grace_seconds + 2.0))
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

        for thread in threads:
            thread.join(timeout=_READER_JOIN_SECONDS)

        state = self._inspect_state(name)
        self._cleanup(name)

        stdout_ref, stdout_truncated = captures.get("stdout", ("", False))
        stderr_ref, stderr_truncated = captures.get("stderr", ("", False))
        duration_ms = self._ms(started)

        if timed_out:
            exit_code = state.get("ExitCode") if state else None
            return SandboxResult(
                exit_code=exit_code,
                timed_out=True,
                oom_killed=False,
                duration_ms=duration_ms,
                stdout_ref=stdout_ref,
                stderr_ref=stderr_ref,
                stdout_truncated=stdout_truncated,
                stderr_truncated=stderr_truncated,
                error=None,
            )
        if state is None:
            error = "sandbox_failed"
            if proc.returncode == 125 and self._daemon_unreachable():
                error = "daemon_unavailable"
            return SandboxResult(
                duration_ms=duration_ms,
                stdout_ref=stdout_ref,
                stderr_ref=stderr_ref,
                stdout_truncated=stdout_truncated,
                stderr_truncated=stderr_truncated,
                error=error,
            )
        return SandboxResult(
            exit_code=state.get("ExitCode"),
            timed_out=False,
            oom_killed=bool(state.get("OOMKilled", False)),
            duration_ms=duration_ms,
            stdout_ref=stdout_ref,
            stderr_ref=stderr_ref,
            stdout_truncated=stdout_truncated,
            stderr_truncated=stderr_truncated,
            error=None,
        )

    # -- helpers -----------------------------------------------------------

    @staticmethod
    def _container_name(spec: SandboxSpec) -> str:
        raw = f"ap-sbx-{spec.run_id}-{spec.attempt}"
        return re.sub(r"[^a-zA-Z0-9_.-]", "-", raw)[:120]

    @staticmethod
    def _ms(started: float) -> int:
        return int(round((time.monotonic() - started) * 1000))

    def _result(self, started: float, *, error: str) -> SandboxResult:
        return SandboxResult(duration_ms=self._ms(started), error=error)

    def _daemon_unreachable(self) -> bool:
        probe = self._exec(["info"])
        return probe is None or probe.returncode != 0

    def _exec(self, args: list[str]) -> subprocess.CompletedProcess[str] | None:
        try:
            return subprocess.run(
                [self.docker_bin, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=_DOCKER_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None

    def _inspect_state(self, name: str) -> dict[str, Any] | None:
        proc = self._exec(["inspect", "--format", "{{json .State}}", name])
        if proc is None or proc.returncode != 0:
            return None
        try:
            state = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return None
        return state if isinstance(state, dict) else None

    def _terminate(self, name: str) -> None:
        self._exec(["kill", "--signal=SIGTERM", name])
        deadline = time.monotonic() + self.grace_seconds
        while time.monotonic() < deadline:
            state = self._inspect_state(name)
            if state is not None and not state.get("Running", False):
                return
            time.sleep(0.05)
        self._exec(["kill", "--signal=SIGKILL", name])

    def _cleanup(self, name: str) -> None:
        self._exec(["rm", "-f", name])
