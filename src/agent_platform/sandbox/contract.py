"""Sandbox contract: specs, limits, facts and the runner protocol.

The sandbox returns facts only. It never writes run state; the worker is the single writer of
terminal transitions (M1 rule).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol


class EgressPolicy(StrEnum):
    NONE = "none"


@dataclass(frozen=True)
class Limits:
    wall_seconds: int = 60
    memory_mb: int = 512
    cpus: float = 1.0
    pids: int = 128
    output_bytes: int = 64 * 1024

    def __post_init__(self) -> None:
        if not (1 <= self.wall_seconds <= 3600):
            raise ValueError("wall_seconds must be between 1 and 3600")
        if self.memory_mb <= 0:
            raise ValueError("memory_mb must be positive")
        if self.cpus <= 0:
            raise ValueError("cpus must be positive")
        if self.pids <= 0:
            raise ValueError("pids must be positive")
        if self.output_bytes <= 0:
            raise ValueError("output_bytes must be positive")


@dataclass(frozen=True)
class SandboxSpec:
    run_id: str
    attempt: int
    attempt_token: str
    image: str
    command: list[str]
    workspace_in: str | None = None
    limits: Limits = field(default_factory=Limits)
    secret_refs: list[str] = field(default_factory=list)
    egress: EgressPolicy = EgressPolicy.NONE

    def __post_init__(self) -> None:
        if not self.run_id:
            raise ValueError("run_id must be non-empty")
        if self.attempt < 1:
            raise ValueError("attempt must be >= 1")
        if not self.attempt_token:
            raise ValueError("attempt_token must be non-empty")
        if not isinstance(self.image, str) or not self.image:
            raise ValueError("image must be a non-empty string")
        if self.image.endswith(":latest"):
            raise ValueError("image must be pinned, not :latest")
        if (
            not isinstance(self.command, list)
            or not self.command
            or any(not isinstance(part, str) or not part for part in self.command)
        ):
            raise ValueError("command must be a non-empty list of non-empty strings")
        try:
            egress = EgressPolicy(self.egress)
        except ValueError as exc:
            raise ValueError(f"unsupported egress policy: {self.egress!r}") from exc
        if egress is not EgressPolicy.NONE:
            raise ValueError("only egress=none is supported in M2")
        object.__setattr__(self, "egress", egress)


@dataclass(frozen=True)
class SandboxResult:
    exit_code: int | None = None
    timed_out: bool = False
    oom_killed: bool = False
    duration_ms: int = 0
    stdout_ref: str = ""
    stderr_ref: str = ""
    stdout_truncated: bool = False
    stderr_truncated: bool = False
    workspace_out: str | None = None
    error: str | None = None


class SandboxRunner(Protocol):
    def run(self, spec: SandboxSpec) -> SandboxResult: ...
