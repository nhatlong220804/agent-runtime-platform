"""M5-T05 unit tests: paired comparison truth table, thresholds and summary."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from agent_platform.db.memory import InMemoryRepository
from agent_platform.diff.compare import (
    CaseMetrics,
    build_summary,
    collect_case_metrics,
    compare_excluded,
    compare_pair,
    concurrency_uncontrolled,
    is_latency_regression,
    latency_regression_threshold_ms,
    normalize_outcome,
)
from agent_platform.domain.models import RunStatus
from agent_platform.model.contracts import ModelCall

ALL_OUTCOMES = (
    "answered",
    "refused",
    "failed",
    "timed_out",
    "cancelled",
    "unknown",
)
COMPLETED = {"answered", "refused"}
FAILURES = {"failed", "timed_out"}


def _metrics(
    outcome: str = "answered",
    *,
    latency_ms: int | None = 100,
    cost_usd: Decimal | str | None = Decimal("0.010000"),
    tokens_in: int | None = 100,
    tokens_out: int | None = 20,
) -> CaseMetrics:
    return CaseMetrics(
        outcome=outcome,
        latency_ms=latency_ms,
        cost_usd=Decimal(cost_usd) if cost_usd is not None else None,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )


def test_normalize_outcome_covers_status_and_workload_outcome_classes():
    assert normalize_outcome(RunStatus.SUCCEEDED, {"ok": True}) == "answered"
    assert normalize_outcome("succeeded", None) == "unknown"
    assert normalize_outcome("succeeded", {"outcome": "answered"}) == "answered"
    assert normalize_outcome("succeeded", {"outcome": "refused"}) == "refused"
    assert normalize_outcome("succeeded", {"outcome": "unknown"}) == "unknown"
    assert normalize_outcome("succeeded", {"outcome": "bogus"}) == "unknown"
    assert normalize_outcome("failed", None) == "failed"
    assert normalize_outcome("timed_out", None) == "timed_out"
    assert normalize_outcome("cancelled", None) == "cancelled"
    for status in ("queued", "running", "blocked"):
        assert normalize_outcome(status, None) == "unknown"
    assert normalize_outcome(RunStatus("succeeded"), {"outcome": 42}) == "unknown"


def test_outcome_flags_truth_table():
    for base in ALL_OUTCOMES:
        for candidate in ALL_OUTCOMES:
            pair = compare_pair(_metrics(base), _metrics(candidate))
            if base == "unknown" or candidate == "unknown":
                assert "invalid_outcome" in (pair.exclusion_reason or "")
                assert pair.flags == []
                continue
            expect_changed = base != candidate
            expect_new = base in COMPLETED and candidate in FAILURES
            expect_fixed = base in FAILURES and candidate in COMPLETED
            assert ("outcome_changed" in pair.flags) is expect_changed, (base, candidate)
            assert ("new_failure" in pair.flags) is expect_new, (base, candidate)
            assert ("fixed_failure" in pair.flags) is expect_fixed, (base, candidate)
            if expect_changed:
                assert "outcome_changed" in pair.explanation_codes
            if expect_new:
                assert "new_failure" in pair.explanation_codes
            if expect_fixed:
                assert "fixed_failure" in pair.explanation_codes


def test_invalid_outcome_exclusions_are_explicit_side_specific():
    pair = compare_pair(
        _metrics("answered"), _metrics("unknown")
    )
    assert pair.excluded_side == "candidate"
    assert pair.exclusion_reason == "invalid_outcome"
    assert pair.flags == [] and pair.explanation_codes == []
    assert pair.cost_delta is None and pair.latency_delta_ms is None

    both = compare_pair(_metrics("unknown"), _metrics("unknown"))
    assert both.excluded_side == "both"
    assert both.exclusion_reason == "invalid_outcome"


def test_latency_threshold_boundary_table():
    assert latency_regression_threshold_ms(1000) == 200
    assert latency_regression_threshold_ms(200) == 50
    assert latency_regression_threshold_ms(253) == 51
    assert latency_regression_threshold_ms(100) == 50
    cases = [
        # base, candidate, expected regression
        (1000, 1199, False),
        (1000, 1200, True),
        (1000, 1400, True),
        (200, 249, False),
        (200, 250, True),
        (249, 298, False),
        (249, 299, True),
        (253, 303, False),
        (253, 304, True),
        (100, 149, False),
        (100, 150, True),
        (500, 400, False),
        (0, 50, True),
        (0, 49, False),
    ]
    for base, candidate, expected in cases:
        assert is_latency_regression(base, candidate) is expected, (base, candidate)
    assert is_latency_regression(None, 1000) is False
    assert is_latency_regression(1000, None) is False
    assert is_latency_regression(1000, 2000, uncontrolled=True) is False

    at_boundary = compare_pair(
        _metrics(latency_ms=1000), _metrics(latency_ms=1200)
    )
    assert "latency_regression" in at_boundary.flags
    assert at_boundary.latency_delta_ms == 200
    below = compare_pair(_metrics(latency_ms=1000), _metrics(latency_ms=1199))
    assert "latency_regression" not in below.flags


def test_latency_regression_only_on_completed_pairs():
    failed_pair = compare_pair(
        _metrics("failed", latency_ms=100),
        _metrics("answered", latency_ms=5000),
    )
    assert "latency_regression" not in failed_pair.flags
    assert "fixed_failure" in failed_pair.flags

    missing_latency = compare_pair(
        _metrics(latency_ms=None), _metrics(latency_ms=500)
    )
    assert "latency_regression" not in missing_latency.flags
    assert "latency_unknown" in missing_latency.explanation_codes


def test_uncontrolled_concurrency_disables_latency_regression_flag():
    assert concurrency_uncontrolled(4, 4) is False
    assert concurrency_uncontrolled(4, 2) is True
    assert concurrency_uncontrolled(2, 4) is True
    assert concurrency_uncontrolled(4, None) is True
    assert concurrency_uncontrolled(None, None) is False

    controlled = compare_pair(
        _metrics(latency_ms=100),
        _metrics(latency_ms=500),
        base_concurrency=4,
        candidate_concurrency=4,
    )
    assert "latency_regression" in controlled.flags
    assert "latency_uncontrolled" not in controlled.explanation_codes

    uncontrolled = compare_pair(
        _metrics(latency_ms=100),
        _metrics(latency_ms=500),
        base_concurrency=4,
        candidate_concurrency=2,
    )
    assert "latency_regression" not in uncontrolled.flags
    assert "latency_uncontrolled" in uncontrolled.explanation_codes
    flagged = compare_pair(
        _metrics(latency_ms=100),
        _metrics(latency_ms=500),
        uncontrolled=True,
    )
    assert "latency_regression" not in flagged.flags
    assert "latency_uncontrolled" in flagged.explanation_codes


def test_cost_and_token_deltas_with_unknown_propagation():
    cheaper = compare_pair(
        _metrics(cost_usd="0.050000", tokens_in=120, tokens_out=30),
        _metrics(cost_usd="0.030000", tokens_in=90, tokens_out=10),
    )
    assert cheaper.cost_delta == Decimal("-0.020000")
    assert cheaper.tokens_in_delta == -30
    assert cheaper.tokens_out_delta == -20
    assert "cost_delta" not in cheaper.flags
    assert "cost_unknown" not in cheaper.explanation_codes

    dearer = compare_pair(
        _metrics(cost_usd="0.030000"),
        _metrics(cost_usd="0.050000"),
    )
    assert dearer.cost_delta == Decimal("0.020000")
    assert "cost_delta" in dearer.flags
    assert "cost_delta_above_threshold" in dearer.explanation_codes

    same = compare_pair(_metrics(cost_usd="0.03"), _metrics(cost_usd="0.03"))
    assert same.cost_delta == Decimal("0.000000")
    assert "cost_delta" not in same.flags

    unknown_cost = compare_pair(
        _metrics(cost_usd=None, tokens_in=None, tokens_out=None),
        _metrics(cost_usd="0.010000"),
    )
    assert unknown_cost.cost_delta is None
    assert unknown_cost.tokens_in_delta is None
    assert unknown_cost.tokens_out_delta is None
    assert unknown_cost.cost_base is None
    assert unknown_cost.cost_candidate == Decimal("0.010000")
    assert "cost_delta" not in unknown_cost.flags
    assert "cost_unknown" in unknown_cost.explanation_codes
    assert "tokens_unknown" in unknown_cost.explanation_codes
    assert unknown_cost.tokens_base is None
    assert unknown_cost.tokens_candidate == {"tokens_in": 100, "tokens_out": 20}


def test_cheaper_but_worse_is_not_an_improvement():
    pairs = []
    for index in range(3):
        base = _metrics(
            "answered",
            cost_usd="0.100000",
            latency_ms=100,
            tokens_in=100,
            tokens_out=20,
        )
        if index < 1:
            candidate = _metrics(
                "answered",
                cost_usd="0.010000",
                latency_ms=100,
                tokens_in=10,
                tokens_out=2,
            )
        else:
            candidate = _metrics(
                "failed",
                cost_usd="0.010000",
                latency_ms=100,
                tokens_in=10,
                tokens_out=2,
            )
        pairs.append(compare_pair(base, candidate))
    summary = build_summary(
        pairs,
        n_fixtures=3,
        base_succeeded=3,
        candidate_succeeded=1,
        deadline_reached=False,
    )
    assert Decimal(summary["cost_delta_sum"]) < 0
    assert summary["answered_base"] == 3
    assert summary["answered_candidate"] == 1
    assert summary["new_failure"] == 2
    assert summary["outcome_changed"] == 2
    assert summary["compared"] == 3 and summary["excluded"] == 0
    assert pairs[1].flags == ["outcome_changed", "new_failure"]
    assert pairs[2].flags == ["outcome_changed", "new_failure"]
    assert summary["fixed_failure"] == 0
    assert summary["unknown_cost_n"] == 0


def test_summary_unknown_never_zero_and_counts_exclusions():
    pairs = [
        compare_pair(
            _metrics(cost_usd="0.100000", tokens_in=100, tokens_out=20),
            _metrics(cost_usd="0.150000", tokens_in=120, tokens_out=25),
        ),
        compare_pair(
            _metrics(cost_usd=None, tokens_in=None, tokens_out=None),
            _metrics(cost_usd="0.020000", tokens_in=10, tokens_out=2),
        ),
        compare_excluded(
            _metrics("answered"),
            None,
            excluded_side="candidate",
            exclusion_reason="candidate_missing_run",
        ),
    ]
    summary = build_summary(
        pairs,
        n_fixtures=3,
        base_succeeded=2,
        candidate_succeeded=2,
        deadline_reached=False,
    )
    assert summary["n_fixtures"] == 3
    assert summary["compared"] == 2
    assert summary["excluded"] == 1
    assert summary["unknown_cost_n"] == 1
    assert summary["unknown_tokens_n"] == 1
    assert summary["cost_delta_sum"] is None
    assert summary["tokens_in_sum"] is None
    assert summary["tokens_out_sum"] is None
    assert summary["cost_delta_sum"] != 0
    assert summary["compared"] + summary["excluded"] == summary["n_fixtures"]
    # A single known pair still reports exact deltas when all pairs are known.
    known = [
        compare_pair(
            _metrics(cost_usd="0.100000", tokens_in=100, tokens_out=20),
            _metrics(cost_usd="0.150000", tokens_in=120, tokens_out=25),
        )
    ]
    known_summary = build_summary(known, n_fixtures=1)
    assert known_summary["cost_delta_sum"] == "0.050000"
    assert known_summary["tokens_in_sum"] == 20
    assert known_summary["tokens_out_sum"] == 5
    assert known_summary["unknown_cost_n"] == 0


def _call(
    run_id: str, *, prompt: int | None, completion: int | None,
    cost_usd: Decimal | None, tokens_unknown: bool = False,
) -> ModelCall:
    return ModelCall(
        id=str(uuid.uuid4()),
        run_id=run_id,
        attempt_token="0" * 8 + "-0000-0000-0000-" + "0" * 12,
        provider="test",
        model="gpt-x",
        pricing_version="v1",
        prompt_tokens=prompt,
        completion_tokens=completion,
        cost_usd=cost_usd,
        tokens_unknown=tokens_unknown,
        outcome="succeeded",
        created_at=datetime(2026, 1, 1, tzinfo=UTC),
    )


def test_collect_case_metrics_reads_run_latency_and_model_calls():
    repo = InMemoryRepository()
    base = datetime(2026, 1, 1, 9, 0, 0, tzinfo=UTC)
    run = type(
        "FakeRun",
        (),
        {
            "id": "run-1",
            "status": RunStatus.SUCCEEDED,
            "output": {"freeform": "answer"},
            "started_at": base,
            "finished_at": base + timedelta(milliseconds=250),
        },
    )()
    metrics = collect_case_metrics(repo, run)
    assert metrics == CaseMetrics(
        outcome="answered",
        latency_ms=250,
        cost_usd=None,
        tokens_in=None,
        tokens_out=None,
    )
    repo.record_model_call(
        _call(
            "run-1",
            prompt=100,
            completion=20,
            cost_usd=Decimal("0.010000"),
        )
    )
    repo.record_model_call(
        _call(
            "run-1",
            prompt=50,
            completion=10,
            cost_usd=Decimal("0.005000"),
        )
    )
    metrics = collect_case_metrics(repo, run)
    assert metrics.cost_usd == Decimal("0.015000")
    assert metrics.tokens_in == 150 and metrics.tokens_out == 30

    repo.record_model_call(
        _call(
            "run-1",
            prompt=None,
            completion=None,
            cost_usd=None,
            tokens_unknown=True,
        )
    )
    unknown = collect_case_metrics(repo, run)
    assert unknown.cost_usd is None
    assert unknown.tokens_in is None and unknown.tokens_out is None
    assert unknown.latency_ms == 250
