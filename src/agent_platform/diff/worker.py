"""Diff job worker (M5-T04): controlled base + candidate run sets, statuses, failures.

One RQ job on the `diffs` queue claims a queued diff (`queued -> running`), creates a base
run and a candidate run per fixture under the same timeout/attempt settings, dispatches them
on the `runs` queue with a bounded concurrency window and waits until terminal or the wait
bound expires. Pending runs at the bound are cancelled and recorded as exclusions. A diff
fails when one side has no succeeded run (`base_run_failures` / `candidate_run_failures`);
partial run failures on either side still produce a comparable diff.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from ..config import Settings
from ..db.repository import SqlRepository, make_engine, make_session_factory
from ..domain.clock import Clock, SystemClock
from ..domain.errors import InvalidRequest, QueueUnavailable
from ..domain.status import RunStatus, is_terminal
from ..service.queue import RQQueue
from ..service.runs import RunService
from .compare import (
    LATENCY_MIN_DELTA_MS,
    LATENCY_RELATIVE_PERCENT,
    CaseMetrics,
    PairComparison,
    build_summary,
    collect_case_metrics,
    compare_excluded,
    compare_pair,
    concurrency_uncontrolled,
)
from .contracts import DIFF_QUEUE_NAME, DiffItem, DiffJob
from .service import DiffService

logger = logging.getLogger("agent_platform.diff")


class DiffWorker:
    def __init__(
        self,
        repository: Any,
        clock: Clock,
        settings: Settings,
        queue: Any,
        *,
        run_service: RunService | None = None,
        service: DiffService | None = None,
    ) -> None:
        self.repo = repository
        self.clock = clock
        self.settings = settings
        self.queue = queue
        self.run_service = run_service or RunService(repository, clock, settings)
        self.service = service or DiffService(
            repository, clock, settings, queue=queue
        )

    def process_diff(self, diff_id: str) -> str:
        job = self.repo.get_diff_job(diff_id)
        if job is None:
            return "not_found"
        claimed = self.service.mark_running(diff_id)
        if claimed is None:
            return "skipped"
        try:
            return self._run(claimed)
        except QueueUnavailable:
            return self._mark_failed(claimed, "queue_unavailable")
        except InvalidRequest:
            return self._mark_failed(claimed, "invalid_diff_request")
        except Exception:
            logger.exception("diff_worker_error diff_id=%s", diff_id)
            return self._mark_failed(claimed, "diff_worker_error")

    def _mark_failed(self, job: DiffJob, error_code: str) -> str:
        updated = self.service.mark_failed(job.id, error_code=error_code)
        return "failed" if updated is not None else "stale"

    def _create_run(
        self,
        job: DiffJob,
        *,
        fixture_id: str,
        side: str,
        version: Any,
        payload: dict[str, Any],
        timeout_seconds: int,
        max_attempts: int,
    ) -> str | None:
        try:
            created = self.run_service.create_run(
                agent_name=version.agent_name,
                agent_version=version.version,
                agent_version_id=version.id,
                input=payload,
                idempotency_key=f"diff:{job.id}:{side}:{fixture_id}",
                timeout_seconds=timeout_seconds,
                max_attempts=max_attempts,
                trigger_type="diff",
            )
        except InvalidRequest:
            return None
        return created.run.id

    def _pair_terminal(self, pair: dict[str, Any]) -> bool:
        for side in ("base", "candidate"):
            run_id = pair[f"{side}_run_id"]
            if run_id is None:
                continue
            run = self.repo.get_run(run_id)
            if run is None or not is_terminal(run.status):
                return False
        return True

    def _run(self, job: DiffJob) -> str:
        started_at = job.started_at or self.clock.now()
        base = self.repo.get_agent_version(job.base_version_id)
        candidate = self.repo.get_agent_version(job.candidate_version_id)
        fixture_set = self.repo.get_fixture_set(job.fixture_set_id)
        if base is None:
            return self._mark_failed(job, "base_version_not_found")
        if candidate is None:
            return self._mark_failed(job, "candidate_version_not_found")
        if fixture_set is None:
            return self._mark_failed(job, "fixture_set_not_found")

        fixtures, _ = self.repo.list_fixtures(
            fixture_set.id, limit=max(fixture_set.item_count, 1), offset=0
        )
        if not fixtures:
            return self._mark_failed(job, "fixture_set_empty")

        settings = job.settings
        concurrency = int(settings["concurrency"])
        base_concurrency = concurrency
        candidate_concurrency = concurrency
        uncontrolled = concurrency_uncontrolled(
            base_concurrency, candidate_concurrency
        )
        timeout_seconds = int(settings["timeout_seconds"])
        max_attempts = int(settings["max_attempts"])
        wait_timeout_seconds = int(settings["wait_timeout_seconds"])
        deadline = started_at + timedelta(seconds=wait_timeout_seconds)

        pairs: list[dict[str, Any]] = []
        for fixture in sorted(fixtures, key=lambda item: (item.name, item.id)):
            base_run_id = self._create_run(
                job,
                fixture_id=fixture.id,
                side="base",
                version=base,
                payload=fixture.payload,
                timeout_seconds=timeout_seconds,
                max_attempts=max_attempts,
            )
            candidate_run_id = self._create_run(
                job,
                fixture_id=fixture.id,
                side="candidate",
                version=candidate,
                payload=fixture.payload,
                timeout_seconds=timeout_seconds,
                max_attempts=max_attempts,
            )
            pairs.append(
                {
                    "fixture": fixture,
                    "base_run_id": base_run_id,
                    "candidate_run_id": candidate_run_id,
                }
            )

        enqueued_ids: set[str] = set()
        active: list[int] = []
        next_index = 0
        timed_out = False
        poll_interval = max(float(self.settings.diff_poll_interval_seconds), 0.01)

        while True:
            while len(active) < concurrency and next_index < len(pairs):
                index = next_index
                next_index += 1
                pair = pairs[index]
                order = (
                    ("base", "candidate") if index % 2 == 0 else ("candidate", "base")
                )
                for side in order:
                    run_id = pair[f"{side}_run_id"]
                    if run_id is None:
                        continue
                    self.queue.enqueue(run_id)
                    enqueued_ids.add(run_id)
                if pair["base_run_id"] is not None or pair["candidate_run_id"] is not None:
                    active.append(index)

            active = [
                index for index in active if not self._pair_terminal(pairs[index])
            ]
            if next_index >= len(pairs) and not active:
                break
            if self.clock.now() >= deadline:
                timed_out = True
                break
            self.clock.sleep(poll_interval)

        items: list[DiffItem] = []
        comparisons: list[PairComparison] = []
        base_succeeded = 0
        candidate_succeeded = 0
        for pair in pairs:
            fixture = pair["fixture"]
            runs: dict[str, Any] = {}
            metrics: dict[str, CaseMetrics | None] = {"base": None, "candidate": None}
            reasons: dict[str, str | None] = {"base": None, "candidate": None}
            for side in ("base", "candidate"):
                run_id = pair[f"{side}_run_id"]
                if run_id is None:
                    runs[side] = None
                    reasons[side] = f"{side}_missing_run"
                    continue
                run = self.repo.get_run(run_id)
                if run is None:
                    runs[side] = None
                    reasons[side] = f"{side}_missing_run"
                    continue
                runs[side] = run
                if not is_terminal(run.status):
                    try:
                        self.run_service.cancel_run(run_id)
                    except Exception:
                        pass
                    reasons[side] = f"{side}_timeout"
                    continue
                if run.status == RunStatus.SUCCEEDED:
                    if side == "base":
                        base_succeeded += 1
                    else:
                        candidate_succeeded += 1
                case_metrics = collect_case_metrics(self.repo, run)
                metrics[side] = case_metrics
                if case_metrics.outcome == "unknown":
                    reasons[side] = "invalid_outcome"

            base_run, candidate_run = runs["base"], runs["candidate"]
            base_reason, candidate_reason = reasons["base"], reasons["candidate"]
            excluded_side: str | None = None
            exclusion_reason: str | None = None
            if base_reason is not None and candidate_reason is not None:
                excluded_side = "both"
                if (
                    base_reason == "invalid_outcome"
                    and candidate_reason == "invalid_outcome"
                ):
                    exclusion_reason = "invalid_outcome"
                else:
                    exclusion_reason = f"{base_reason}+{candidate_reason}"[:64]
            elif base_reason is not None:
                excluded_side = "base"
                exclusion_reason = base_reason
            elif candidate_reason is not None:
                excluded_side = "candidate"
                exclusion_reason = candidate_reason

            if excluded_side is not None:
                comparison = compare_excluded(
                    metrics["base"],
                    metrics["candidate"],
                    excluded_side=excluded_side,
                    exclusion_reason=exclusion_reason or "excluded",
                )
            else:
                comparison = compare_pair(
                    metrics["base"],
                    metrics["candidate"],
                    uncontrolled=uncontrolled,
                    base_concurrency=base_concurrency,
                    candidate_concurrency=candidate_concurrency,
                )
            comparisons.append(comparison)
            items.append(
                DiffItem(
                    id=str(uuid.uuid4()),
                    diff_id=job.id,
                    fixture_id=fixture.id,
                    base_run_id=(
                        base_run.id if base_run is not None else pair["base_run_id"]
                    ),
                    candidate_run_id=(
                        candidate_run.id
                        if candidate_run is not None
                        else pair["candidate_run_id"]
                    ),
                    outcome_base=comparison.outcome_base,
                    outcome_candidate=comparison.outcome_candidate,
                    latency_base_ms=comparison.latency_base_ms,
                    latency_candidate_ms=comparison.latency_candidate_ms,
                    cost_base=comparison.cost_base,
                    cost_candidate=comparison.cost_candidate,
                    tokens_base=comparison.tokens_base,
                    tokens_candidate=comparison.tokens_candidate,
                    flags=list(comparison.flags),
                    explanation_codes=list(comparison.explanation_codes),
                    excluded_side=comparison.excluded_side,
                    exclusion_reason=comparison.exclusion_reason,
                )
            )

        self.repo.create_diff_items(items)
        finished_at = self.clock.now()
        summary = build_summary(
            comparisons,
            n_fixtures=len(pairs),
            base_succeeded=base_succeeded,
            candidate_succeeded=candidate_succeeded,
            deadline_reached=timed_out,
        )
        provenance = {
            "config_hashes": {
                "base": base.config_hash,
                "candidate": candidate.config_hash,
            },
            "fixture_hash": fixture_set.hash,
            "fixture_set_id": fixture_set.id,
            "concurrency": concurrency,
            "concurrency_base": base_concurrency,
            "concurrency_candidate": candidate_concurrency,
            "uncontrolled": uncontrolled,
            "latency_threshold": {
                "min_ms": LATENCY_MIN_DELTA_MS,
                "relative_percent": LATENCY_RELATIVE_PERCENT,
            },
            "timeout_seconds": timeout_seconds,
            "max_attempts": max_attempts,
            "wait_timeout_seconds": wait_timeout_seconds,
            "environment": {"runner": self.settings.runner},
            "started_at": started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
        }

        if base_succeeded == 0:
            updated = self.service.mark_failed(
                job.id,
                error_code="base_run_failures",
                summary=summary,
                provenance=provenance,
            )
            return "failed" if updated is not None else "stale"
        if candidate_succeeded == 0:
            updated = self.service.mark_failed(
                job.id,
                error_code="candidate_run_failures",
                summary=summary,
                provenance=provenance,
            )
            return "failed" if updated is not None else "stale"
        updated = self.service.mark_succeeded(
            job.id, summary=summary, provenance=provenance
        )
        return "succeeded" if updated is not None else "stale"


def process_diff_job(diff_id: str) -> str:
    settings = Settings.from_env()
    engine = make_engine(settings.database_url)
    try:
        repository = SqlRepository(make_session_factory(engine))
        clock = SystemClock()
        queue = RQQueue(settings.redis_url)
        worker = DiffWorker(repository, clock, settings, queue)
        return worker.process_diff(diff_id)
    finally:
        engine.dispose()


def main() -> None:
    """Process the `diffs` RQ queue until stopped (feature-flagged)."""
    from ..observability.logs import configure_json_logging
    from ..service.queue import rq_worker_class

    configure_json_logging(component="diff-worker")
    settings = Settings.from_env()
    if not settings.diff_worker_enabled:
        logger.info(
            "diff worker disabled (set DIFF_WORKER_ENABLED=true to run)",
            extra={"event": "diff_worker_flag"},
        )
        return
    queue = RQQueue(settings.redis_url, diff_queue_name=DIFF_QUEUE_NAME)
    worker_class = rq_worker_class(simple_worker=settings.rq_simple_worker)
    worker = worker_class([queue.diff_queue], connection=queue.connection)
    worker.work(with_scheduler=False)


if __name__ == "__main__":
    main()
