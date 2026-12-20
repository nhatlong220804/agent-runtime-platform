"""Failover-safe RQ delayed-job scheduler (M3-T15).

Retry backoffs and reaper requeues enqueue delayed RQ jobs (`enqueue_in`), which live in RQ's
`ScheduledJobRegistry` until a scheduler moves them to the live queue. RQ's built-in
`Worker.work(with_scheduler=True)` starts a scheduler process only on the worker that wins the
Redis scheduler lock at startup, and the losing worker never retries; if the lock-owning worker
dies, delayed jobs can sit unscheduled until that container restarts.

Every worker instead runs this lightweight tick loop:
- acquire or refresh the same `rq:scheduler-lock:<queue>` lock using RQ's `RQScheduler`;
- immediately shorten the lock TTL to `lock_ttl_seconds` while keeping the same owner token;
- only the current owner calls `enqueue_scheduled_jobs()`.

When the owner dies or is frozen, another worker takes over after at most `lock_ttl_seconds`
plus one tick, so delayed retries resume promptly without a restarted container.
"""

from __future__ import annotations

import logging
import threading
import uuid
from typing import Any

from rq.scheduler import RQScheduler

logger = logging.getLogger("agent_platform.retry_scheduler")

DEFAULT_TICK_SECONDS = 1.0
DEFAULT_LOCK_TTL_SECONDS = 5

_SHORTEN_TTL_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return 0
"""


def _shorten_lock_ttl(
    connection: Any, lock_key: str, owner_token: str, ttl_seconds: int
) -> bool:
    """Atomically reduce the lock TTL only if `owner_token` still owns the key."""
    script = connection.register_script(_SHORTEN_TTL_SCRIPT)
    return bool(script(keys=[lock_key], args=[owner_token, int(ttl_seconds)]))


class RetryScheduler:
    def __init__(
        self,
        queue: Any,
        *,
        queue_name: str = "runs",
        tick_seconds: float = DEFAULT_TICK_SECONDS,
        lock_ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
        owner_token: str | None = None,
    ) -> None:
        self.queue = queue
        self.queue_name = queue_name
        self.tick_seconds = tick_seconds
        self.lock_ttl_seconds = lock_ttl_seconds
        self.owner_token = owner_token or uuid.uuid4().hex
        self._scheduler: Any = None

    def _ensure_scheduler(self) -> Any:
        if self._scheduler is None:
            self._scheduler = RQScheduler(
                [self.queue_name],
                connection=self.queue.connection,
                # RQ uses interval + 60 as the EXPIRE argument, which must be an int; our loop
                # controls cadence and immediately shortens the lock TTL to lock_ttl_seconds.
                interval=1,
                name=self.owner_token,
            )
        return self._scheduler

    def tick(self) -> bool:
        """Own the lock and move due delayed jobs, or return False when another owns it."""
        try:
            scheduler = self._ensure_scheduler()
            scheduler.acquire_locks()
            if self.queue_name not in scheduler.acquired_locks:
                return False
            lock_key = scheduler.get_locking_key(self.queue_name)
            if not _shorten_lock_ttl(
                scheduler.connection,
                lock_key,
                scheduler.name,
                self.lock_ttl_seconds,
            ):
                # Lock was taken between acquire and shorten; do not schedule.
                return False
            scheduler.enqueue_scheduled_jobs()
            return True
        except Exception:
            logger.exception(
                "retry scheduler tick failed",
                extra={"event": "retry_scheduler_tick_failed"},
            )
            return False

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        stop = stop_event or threading.Event()
        was_owner = False
        while not stop.is_set():
            owned = self.tick()
            if owned and not was_owner:
                logger.info(
                    "retry scheduler lock acquired for %s",
                    self.queue_name,
                    extra={"event": "retry_scheduler_lock_acquired"},
                )
            elif was_owner and not owned:
                logger.warning(
                    "retry scheduler lock lost for %s",
                    self.queue_name,
                    extra={"event": "retry_scheduler_lock_lost"},
                )
            was_owner = owned
            stop.wait(self.tick_seconds)
        self.release()

    def release(self) -> None:
        if self._scheduler is None:
            return
        try:
            self._scheduler.release_locks()
        except Exception:
            logger.warning(
                "retry scheduler lock release failed",
                extra={"event": "retry_scheduler_release_failed"},
            )


def start_retry_scheduler_thread(retry_scheduler: Any) -> threading.Thread:
    thread = threading.Thread(
        target=retry_scheduler.run_forever,
        name="agent-retry-scheduler",
        daemon=True,
    )
    thread.start()
    return thread
