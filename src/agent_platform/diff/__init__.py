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
from .contracts import (
    DIFF_ITEM_FLAGS,
    DIFF_QUEUE_NAME,
    DIFF_STATUSES,
    DiffExclusion,
    DiffFlaggedItem,
    DiffItem,
    DiffJob,
)
from .errors import DiffItemNotFound, DiffNotFound
from .service import (
    DiffService,
    derive_exclusions,
    derive_fixed_failures,
    derive_regressions,
    normalize_diff_settings,
)

__all__ = [
    "DIFF_ITEM_FLAGS",
    "DIFF_QUEUE_NAME",
    "DIFF_STATUSES",
    "CaseMetrics",
    "DiffExclusion",
    "DiffFlaggedItem",
    "DiffItem",
    "DiffItemNotFound",
    "DiffJob",
    "DiffNotFound",
    "DiffService",
    "PairComparison",
    "build_summary",
    "collect_case_metrics",
    "compare_excluded",
    "compare_pair",
    "concurrency_uncontrolled",
    "derive_exclusions",
    "derive_fixed_failures",
    "derive_regressions",
    "is_latency_regression",
    "latency_regression_threshold_ms",
    "normalize_diff_settings",
    "normalize_outcome",
]
