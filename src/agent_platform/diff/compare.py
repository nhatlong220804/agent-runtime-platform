"""M5-T05 paired comparison rules (ADR 008).

Pure functions for outcome classes, latency threshold, cost/token deltas with
explicit unknown propagation, flags/explanation codes and summary counts.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

OUTCOME_ANSWERED = "answered"
OUTCOME_REFUSED = "refused"
OUTCOME_FAILED = "failed"
OUTCOME_TIMED_OUT = "timed_out"
OUTCOME_CANCELLED = "cancelled"
OUTCOME_UNKNOWN = "unknown"

OUTCOME_CLASSES = (
    OUTCOME_ANSWERED,
    OUTCOME_REFUSED,
    OUTCOME_FAILED,
    OUTCOME_TIMED_OUT,
    OUTCOME_CANCELLED,
    OUTCOME_UNKNOWN,
)
COMPLETED_OUTCOMES = frozenset({OUTCOME_ANSWERED, OUTCOME_REFUSED})
FAILURE_OUTCOMES = frozenset({OUTCOME_FAILED, OUTCOME_TIMED_OUT})

LATENCY_MIN_DELTA_MS = 50
LATENCY_RELATIVE_PERCENT = 20
MONEY_QUANTUM = Decimal("0.000001")


def _money(value: Decimal) -> str:
    return str(value.quantize(MONEY_QUANTUM))


@dataclass(frozen=True)
class CaseMetrics:
    outcome: str
    latency_ms: int | None = None
    cost_usd: Decimal | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None


@dataclass(frozen=True)
class PairComparison:
    outcome_base: str | None
    outcome_candidate: str | None
    latency_base_ms: int | None
    latency_candidate_ms: int | None
    cost_base: Decimal | None
    cost_candidate: Decimal | None
    tokens_base: dict[str, int] | None
    tokens_candidate: dict[str, int] | None
    flags: list[str]
    explanation_codes: list[str]
    excluded_side: str | None = None
    exclusion_reason: str | None = None
    latency_delta_ms: int | None = None
    cost_delta: Decimal | None = None
    tokens_in_delta: int | None = None
    tokens_out_delta: int | None = None


def normalize_outcome(status: Any, output: dict[str, Any] | None) -> str:
    """Map a run status/output to one of the six ADR 008 outcome classes."""
    value = str(status)
    if value == OUTCOME_CANCELLED:
        return OUTCOME_CANCELLED
    if value == OUTCOME_TIMED_OUT:
        return OUTCOME_TIMED_OUT
    if value == OUTCOME_FAILED:
        return OUTCOME_FAILED
    if value != "succeeded":
        return OUTCOME_UNKNOWN
    if not isinstance(output, dict):
        return OUTCOME_UNKNOWN
    raw = output.get("outcome")
    if raw is None:
        return OUTCOME_ANSWERED
    if isinstance(raw, str) and raw in OUTCOME_CLASSES:
        return raw
    return OUTCOME_UNKNOWN


def latency_regression_threshold_ms(base_ms: int) -> int:
    """Smallest integer delta_ms satisfying delta >= max(50, 20% of base)."""
    relative = (base_ms + 4) // 5 if base_ms > 0 else 0
    return max(LATENCY_MIN_DELTA_MS, relative)


def concurrency_uncontrolled(
    base_concurrency: int | None, candidate_concurrency: int | None
) -> bool:
    if base_concurrency is None and candidate_concurrency is None:
        return False
    return base_concurrency != candidate_concurrency


def is_latency_regression(
    base_ms: int | None,
    candidate_ms: int | None,
    *,
    uncontrolled: bool = False,
    base_concurrency: int | None = None,
    candidate_concurrency: int | None = None,
) -> bool:
    if uncontrolled or concurrency_uncontrolled(base_concurrency, candidate_concurrency):
        return False
    if base_ms is None or candidate_ms is None:
        return False
    if base_ms < 0 or candidate_ms < 0:
        return False
    delta = candidate_ms - base_ms
    if delta < 0:
        return False
    return delta >= latency_regression_threshold_ms(base_ms)


def _tokens_snapshot(metrics: CaseMetrics | None) -> dict[str, int] | None:
    if metrics is None:
        return None
    if metrics.tokens_in is None or metrics.tokens_out is None:
        return None
    return {"tokens_in": metrics.tokens_in, "tokens_out": metrics.tokens_out}


def _unique(codes: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for code in codes:
        if code not in seen:
            seen.add(code)
            ordered.append(code)
    return ordered


def compare_excluded(
    base: CaseMetrics | None,
    candidate: CaseMetrics | None,
    *,
    excluded_side: str,
    exclusion_reason: str,
) -> PairComparison:
    return PairComparison(
        outcome_base=base.outcome if base is not None else None,
        outcome_candidate=candidate.outcome if candidate is not None else None,
        latency_base_ms=base.latency_ms if base is not None else None,
        latency_candidate_ms=candidate.latency_ms if candidate is not None else None,
        cost_base=base.cost_usd if base is not None else None,
        cost_candidate=candidate.cost_usd if candidate is not None else None,
        tokens_base=_tokens_snapshot(base),
        tokens_candidate=_tokens_snapshot(candidate),
        flags=[],
        explanation_codes=[],
        excluded_side=excluded_side,
        exclusion_reason=exclusion_reason,
    )


def compare_pair(
    base: CaseMetrics,
    candidate: CaseMetrics,
    *,
    uncontrolled: bool = False,
    base_concurrency: int | None = None,
    candidate_concurrency: int | None = None,
) -> PairComparison:
    invalid_base = base.outcome not in OUTCOME_CLASSES or base.outcome == OUTCOME_UNKNOWN
    invalid_candidate = (
        candidate.outcome not in OUTCOME_CLASSES
        or candidate.outcome == OUTCOME_UNKNOWN
    )
    if invalid_base and invalid_candidate:
        return compare_excluded(
            base,
            candidate,
            excluded_side="both",
            exclusion_reason="invalid_outcome",
        )
    if invalid_base:
        return compare_excluded(
            base,
            candidate,
            excluded_side="base",
            exclusion_reason="invalid_outcome",
        )
    if invalid_candidate:
        return compare_excluded(
            base,
            candidate,
            excluded_side="candidate",
            exclusion_reason="invalid_outcome",
        )

    flags: list[str] = []
    codes: list[str] = []

    if base.outcome != candidate.outcome:
        flags.append("outcome_changed")
        codes.append("outcome_changed")
    if base.outcome in COMPLETED_OUTCOMES and candidate.outcome in FAILURE_OUTCOMES:
        flags.append("new_failure")
        codes.append("new_failure")
    if base.outcome in FAILURE_OUTCOMES and candidate.outcome in COMPLETED_OUTCOMES:
        flags.append("fixed_failure")
        codes.append("fixed_failure")

    effective_uncontrolled = uncontrolled or concurrency_uncontrolled(
        base_concurrency, candidate_concurrency
    )
    latency_delta = None
    if base.latency_ms is not None and candidate.latency_ms is not None:
        latency_delta = candidate.latency_ms - base.latency_ms
    both_completed = (
        base.outcome in COMPLETED_OUTCOMES and candidate.outcome in COMPLETED_OUTCOMES
    )
    if both_completed:
        if base.latency_ms is None or candidate.latency_ms is None:
            codes.append("latency_unknown")
        elif is_latency_regression(base.latency_ms, candidate.latency_ms):
            if effective_uncontrolled:
                codes.append("latency_uncontrolled")
            else:
                flags.append("latency_regression")
                codes.append("latency_regression")
    elif base.latency_ms is None or candidate.latency_ms is None:
        codes.append("latency_unknown")

    cost_delta: Decimal | None = None
    if base.cost_usd is not None and candidate.cost_usd is not None:
        cost_delta = Decimal(candidate.cost_usd) - Decimal(base.cost_usd)
        if cost_delta > 0:
            flags.append("cost_delta")
            codes.append("cost_delta_above_threshold")
    else:
        codes.append("cost_unknown")

    tokens_in_delta: int | None = None
    tokens_out_delta: int | None = None
    if (
        base.tokens_in is not None
        and base.tokens_out is not None
        and candidate.tokens_in is not None
        and candidate.tokens_out is not None
    ):
        tokens_in_delta = candidate.tokens_in - base.tokens_in
        tokens_out_delta = candidate.tokens_out - base.tokens_out
    else:
        codes.append("tokens_unknown")

    return PairComparison(
        outcome_base=base.outcome,
        outcome_candidate=candidate.outcome,
        latency_base_ms=base.latency_ms,
        latency_candidate_ms=candidate.latency_ms,
        cost_base=base.cost_usd,
        cost_candidate=candidate.cost_usd,
        tokens_base=_tokens_snapshot(base),
        tokens_candidate=_tokens_snapshot(candidate),
        flags=flags,
        explanation_codes=_unique(codes),
        latency_delta_ms=latency_delta,
        cost_delta=cost_delta,
        tokens_in_delta=tokens_in_delta,
        tokens_out_delta=tokens_out_delta,
    )


def collect_case_metrics(repo: Any, run: Any) -> CaseMetrics:
    """Normalise a terminal run's outcome and observability metrics."""
    outcome = normalize_outcome(run.status, run.output)
    latency_ms: int | None = None
    started_at = getattr(run, "started_at", None)
    finished_at = getattr(run, "finished_at", None)
    if started_at is not None and finished_at is not None:
        delta = (finished_at - started_at).total_seconds() * 1000
        if delta >= 0:
            latency_ms = int(round(delta))

    calls = repo.list_model_calls(run_id=run.id)
    tokens_in: int | None = None
    tokens_out: int | None = None
    cost_usd: Decimal | None = None
    if calls:
        if not any(
            call.tokens_unknown
            or call.prompt_tokens is None
            or call.completion_tokens is None
            for call in calls
        ):
            tokens_in = sum(int(call.prompt_tokens) for call in calls)
            tokens_out = sum(int(call.completion_tokens) for call in calls)
        if not any(call.cost_usd is None for call in calls):
            cost_usd = sum((Decimal(call.cost_usd) for call in calls), Decimal("0"))

    return CaseMetrics(
        outcome=outcome,
        latency_ms=latency_ms,
        cost_usd=cost_usd,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )


def build_summary(
    pairs: Sequence[PairComparison],
    *,
    n_fixtures: int,
    base_succeeded: int = 0,
    candidate_succeeded: int = 0,
    deadline_reached: bool = False,
) -> dict[str, Any]:
    compared = [pair for pair in pairs if pair.excluded_side is None]
    excluded = len(pairs) - len(compared)

    def count_flag(flag: str) -> int:
        return sum(1 for pair in compared if flag in pair.flags)

    unknown_cost_n = sum(
        1 for pair in compared if pair.cost_delta is None
    )
    unknown_tokens_n = sum(
        1
        for pair in compared
        if pair.tokens_in_delta is None or pair.tokens_out_delta is None
    )
    if unknown_cost_n == 0:
        cost_total = sum(
            (pair.cost_delta for pair in compared if pair.cost_delta is not None),
            Decimal("0"),
        )
        cost_delta_sum: str | None = _money(cost_total)
    else:
        cost_delta_sum = None
    if unknown_tokens_n == 0:
        tokens_in_sum: int | None = sum(
            pair.tokens_in_delta for pair in compared if pair.tokens_in_delta is not None
        )
        tokens_out_sum: int | None = sum(
            pair.tokens_out_delta
            for pair in compared
            if pair.tokens_out_delta is not None
        )
    else:
        tokens_in_sum = None
        tokens_out_sum = None

    return {
        "n_fixtures": n_fixtures,
        "compared": len(compared),
        "excluded": excluded,
        "outcome_changed": count_flag("outcome_changed"),
        "new_failure": count_flag("new_failure"),
        "fixed_failure": count_flag("fixed_failure"),
        "latency_regression": count_flag("latency_regression"),
        "cost_delta_sum": cost_delta_sum,
        "tokens_in_sum": tokens_in_sum,
        "tokens_out_sum": tokens_out_sum,
        "unknown_cost_n": unknown_cost_n,
        "unknown_tokens_n": unknown_tokens_n,
        "answered_base": sum(
            1 for pair in compared if pair.outcome_base == OUTCOME_ANSWERED
        ),
        "answered_candidate": sum(
            1 for pair in compared if pair.outcome_candidate == OUTCOME_ANSWERED
        ),
        "base_succeeded": base_succeeded,
        "candidate_succeeded": candidate_succeeded,
        "deadline_reached": deadline_reached,
    }


__all__ = [
    "CaseMetrics",
    "COMPLETED_OUTCOMES",
    "FAILURE_OUTCOMES",
    "LATENCY_MIN_DELTA_MS",
    "LATENCY_RELATIVE_PERCENT",
    "OUTCOME_CLASSES",
    "PairComparison",
    "build_summary",
    "collect_case_metrics",
    "compare_excluded",
    "compare_pair",
    "concurrency_uncontrolled",
    "is_latency_regression",
    "latency_regression_threshold_ms",
    "normalize_outcome",
]
