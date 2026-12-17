"""Docker CLI sandbox runner (M2).

Runs one container per attempt and returns facts: exit code, timeout, OOM kill and infra error.
Only the worker maps those facts onto the M1 run lifecycle. The container runs as uid 10001 with
--cap-drop ALL, no-new-privileges, read-only rootfs, tmpfs /work, network none and pids/cpu/memory
limits (M2-T03). Bounded output (T04) and SIGTERM -> grace -> SIGKILL (T05) arrive next.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from typing import Any

from .contract import SandboxResult, SandboxSpec

_DOCKER_TIMEOUT_SECONDS = 15.0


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
    def __init__(self, docker_bin: str = "docker") -> None:
        self.docker_bin = docker_bin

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
            proc = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=spec.limits.wall_seconds,
            )
        except subprocess.TimeoutExpired:
            self._kill(name)
            state = self._inspect_state(name)
            exit_code = state.get("ExitCode") if state else None
            self._cleanup(name)
            return SandboxResult(
                exit_code=exit_code,
                timed_out=True,
                oom_killed=False,
                duration_ms=self._ms(started),
                error=None,
            )
        except OSError:
            return self._result(started, error="daemon_unavailable")

        state = self._inspect_state(name)
        self._cleanup(name)
        if state is None:
            stderr = proc.stderr or ""
            error = "daemon_unavailable" if _is_daemon_error(stderr) else "sandbox_failed"
            return self._result(started, error=error)
        return SandboxResult(
            exit_code=state.get("ExitCode"),
            timed_out=False,
            oom_killed=bool(state.get("OOMKilled", False)),
            duration_ms=self._ms(started),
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

    def _kill(self, name: str) -> None:
        self._exec(["kill", name])

    def _cleanup(self, name: str) -> None:
        self._exec(["rm", "-f", name])
