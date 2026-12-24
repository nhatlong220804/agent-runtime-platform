"""M5 version diff jobs, workers and console support."""

from .compare import (
    CaseMetrics,
    PairComparison,
    build_summary,
    collect_case_metrics,
    compare_excluded,
    compare_pair,
    concurrency_uncontrolled,
    is_latency_regression,
    latency_regression_threshold_ms,
    normalize_outcome,
)
from .contracts import DIFF_QUEUE_NAME, DIFF_STATUSES, DiffItem, DiffJob
from .errors import DiffNotFound
from .service import DiffService, normalize_diff_settings

__all__ = [
    "DIFF_QUEUE_NAME",
    "DIFF_STATUSES",
    "CaseMetrics",
    "DiffItem",
    "DiffJob",
    "DiffNotFound",
    "DiffService",
    "PairComparison",
    "build_summary",
    "collect_case_metrics",
    "compare_excluded",
    "compare_pair",
    "concurrency_uncontrolled",
    "is_latency_regression",
    "latency_regression_threshold_ms",
    "normalize_diff_settings",
    "normalize_outcome",
]
