"""Bounded stdout/stderr capture to store keys (M2-T04).

Streams are drained completely so a chatty container can never block on a full pipe, while only
the first `limit` bytes are persisted. Truncation is reported as a fact, never hidden.
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

CHUNK_SIZE = 8192


@dataclass(frozen=True)
class CaptureInfo:
    total_bytes: int
    stored_bytes: int
    truncated: bool


def capture_stream(stream: BinaryIO, sink: BinaryIO, limit: int) -> CaptureInfo:
    total = 0
    stored = 0
    while True:
        chunk = stream.read(CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        remaining = limit - stored
        if remaining > 0:
            part = chunk[:remaining]
            sink.write(part)
            stored += len(part)
    return CaptureInfo(total_bytes=total, stored_bytes=stored, truncated=total > stored)


class OutputStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    @staticmethod
    def relative_key(run_id: str, attempt: int, stream_name: str) -> str:
        safe_run = re.sub(r"[^A-Za-z0-9_-]", "_", run_id) or "run"
        return f"outputs/{safe_run}/{attempt}/{stream_name}.txt"

    def capture(
        self,
        run_id: str,
        attempt: int,
        stream_name: str,
        stream: BinaryIO,
        limit: int,
    ) -> tuple[str, bool]:
        key = self.relative_key(run_id, attempt, stream_name)
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
        try:
            with tmp.open("wb") as sink:
                info = capture_stream(stream, sink, limit)
            os.replace(tmp, dest)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        return key, info.truncated
