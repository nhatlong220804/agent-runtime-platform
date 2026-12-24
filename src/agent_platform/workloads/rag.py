"""Thin `rag-banking-assistant` workload adapter for version diffs (M5-T12).

The platform does not rebuild the RAG answerer. `RagWorkloadRunner` reads the immutable
agent-version config and calls the sibling RAG project's real `ExtractiveAnswerer` over its
corpus and golden questions, mapping the result to an explicit `answered` / `refused` outcome
that the M5 diff comparator already understands. Optional extras: `numpy`, `rank-bm25` and
`fastembed` (`pip install -e ".[rag]"`), plus a checkout of the RAG project at
`RAG_PROJECT_PATH` (defaults to the sibling `02-rag-agent` checkout).

Supported version settings (strict; unknown keys fail closed):

```json
{
  "workload": "rag-banking-assistant",
  "chunking": {"strategy": "fixed", "size": 600, "overlap": 80},
  "retrieval_k": 5,
  "min_overlap": 0.3
}
```
"""

from __future__ import annotations

import math
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from ..worker.runner import RunContext, RunnerPermanentError

RAG_WORKLOAD = "rag-banking-assistant"
DEFAULT_STRATEGY = "fixed"
DEFAULT_SIZE = 600
DEFAULT_OVERLAP = 80
DEFAULT_RETRIEVAL_K = 5
DEFAULT_MIN_OVERLAP = 0.3
CHUNK_STRATEGIES = frozenset({"fixed", "heading"})
ALLOWED_SETTINGS_KEYS = frozenset(
    {"workload", "chunking", "retrieval_k", "min_overlap"}
)
CHUNKING_KEYS = frozenset({"strategy", "size", "overlap"})
MAX_RETRIEVAL_K = 20
MAX_ANSWER_CHARS = 2000
MAX_CITATIONS = 20


class RagConfigError(ValueError):
    """The stored version settings are not a valid RAG workload config."""


class RagEvaluatorUnavailable(RuntimeError):
    """The sibling RAG project or its optional dependencies cannot be loaded."""


@dataclass(frozen=True)
class RagVersionConfig:
    strategy: str = DEFAULT_STRATEGY
    size: int = DEFAULT_SIZE
    overlap: int = DEFAULT_OVERLAP
    k: int = DEFAULT_RETRIEVAL_K
    min_overlap: float = DEFAULT_MIN_OVERLAP


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_chunking(raw: Any) -> tuple[str, int, int]:
    if raw is None:
        return DEFAULT_STRATEGY, DEFAULT_SIZE, DEFAULT_OVERLAP
    if not isinstance(raw, Mapping):
        raise RagConfigError("settings.chunking must be an object")
    unknown = sorted(set(raw) - CHUNKING_KEYS)
    if unknown:
        raise RagConfigError(f"unknown chunking settings: {', '.join(unknown)}")
    strategy = raw.get("strategy", DEFAULT_STRATEGY)
    if not isinstance(strategy, str) or strategy not in CHUNK_STRATEGIES:
        raise RagConfigError("chunking.strategy must be 'fixed' or 'heading'")
    size = raw.get("size", DEFAULT_SIZE)
    if not _is_int(size) or not (1 <= size <= 10_000):
        raise RagConfigError("chunking.size must be an integer in 1..10000")
    overlap = raw.get("overlap", DEFAULT_OVERLAP)
    if not _is_int(overlap) or not (0 <= overlap < size):
        raise RagConfigError("chunking.overlap must be an integer in 0..size-1")
    return strategy, size, overlap


def parse_rag_settings(settings: Any) -> RagVersionConfig:
    """Validate and normalize a version's RAG workload settings."""
    if not isinstance(settings, Mapping):
        raise RagConfigError("settings must be an object")
    unknown = sorted(set(settings) - ALLOWED_SETTINGS_KEYS)
    if unknown:
        raise RagConfigError(f"unknown settings: {', '.join(unknown)}")
    if settings.get("workload") != RAG_WORKLOAD:
        raise RagConfigError(f"settings.workload must be {RAG_WORKLOAD!r}")
    strategy, size, overlap = _parse_chunking(settings.get("chunking"))
    k = settings.get("retrieval_k", DEFAULT_RETRIEVAL_K)
    if not _is_int(k) or not (1 <= k <= MAX_RETRIEVAL_K):
        raise RagConfigError(
            f"retrieval_k must be an integer in 1..{MAX_RETRIEVAL_K}"
        )
    raw_min = settings.get("min_overlap", DEFAULT_MIN_OVERLAP)
    if isinstance(raw_min, bool) or not isinstance(raw_min, (int, float)):
        raise RagConfigError("min_overlap must be a number in 0..1")
    min_overlap = float(raw_min)
    if not math.isfinite(min_overlap) or not (0.0 <= min_overlap <= 1.0):
        raise RagConfigError("min_overlap must be a number in 0..1")
    return RagVersionConfig(
        strategy=strategy, size=size, overlap=overlap, k=k, min_overlap=min_overlap
    )


def default_rag_project_path() -> Path:
    """Sibling `02-rag-agent` checkout next to this repository."""
    return Path(__file__).resolve().parents[4] / "02-rag-agent"


_EVALUATORS: dict[str, RagProjectEvaluator] = {}


def get_rag_evaluator(settings: Settings | None = None) -> RagProjectEvaluator:
    """Return the worker-process evaluator for the configured RAG project.

    Reusing one evaluator keeps the built retrieval index/embedder across per-run RQ jobs in
    the same worker process (e.g. `SimpleWorker`). A fresh process starts cold by design.
    """
    settings = settings or Settings()
    project_path = (
        Path(settings.rag_project_path)
        if settings.rag_project_path
        else default_rag_project_path()
    )
    key = str(project_path)
    evaluator = _EVALUATORS.get(key)
    if evaluator is None:
        evaluator = RagProjectEvaluator(project_path)
        _EVALUATORS[key] = evaluator
    return evaluator


def clear_evaluator_cache() -> None:
    """Test helper: drop cached evaluators/indexes."""
    _EVALUATORS.clear()


class RagProjectEvaluator:
    """Thin adapter over the sibling RAG project's real extractive answerer.

    Modules are imported lazily so the platform package and unit tests do not require the RAG
    project or its heavy optional dependencies. Built indexes are cached per
    `(chunking, model)` within the worker process.
    """

    def __init__(
        self,
        project_path: str | Path | None = None,
        *,
        corpus_path: str | Path | None = None,
    ) -> None:
        self.project_path = (
            Path(project_path) if project_path else default_rag_project_path()
        )
        self.corpus_path = (
            Path(corpus_path) if corpus_path else self.project_path / "data" / "corpus"
        )
        self._modules: dict[str, Any] | None = None
        self._indexes: dict[tuple[str, int, int, str], Any] = {}

    def _load_modules(self) -> dict[str, Any]:
        if self._modules is not None:
            return self._modules
        if not self.project_path.is_dir():
            raise RagEvaluatorUnavailable(
                f"rag-banking-assistant project not found: {self.project_path}"
            )
        if not self.corpus_path.is_dir():
            raise RagEvaluatorUnavailable(
                f"rag-banking-assistant corpus not found: {self.corpus_path}"
            )
        root = str(self.project_path)
        if root not in sys.path:
            sys.path.insert(0, root)
        try:
            from fastembed import TextEmbedding
            from src.rag.answer import ExtractiveAnswerer
            from src.rag.chunk import chunk_pages
            from src.rag.ingest import read_corpus
            from src.rag.retrieve import HybridIndex
        except Exception as exc:  # noqa: BLE001 - optional dependency/project boundary
            raise RagEvaluatorUnavailable(
                "cannot load rag-banking-assistant modules (install the 'rag' extra and set "
                f"RAG_PROJECT_PATH): {type(exc).__name__}: {exc}"
            ) from exc
        self._modules = {
            "TextEmbedding": TextEmbedding,
            "ExtractiveAnswerer": ExtractiveAnswerer,
            "chunk_pages": chunk_pages,
            "read_corpus": read_corpus,
            "HybridIndex": HybridIndex,
        }
        return self._modules

    def _index_for(self, config: RagVersionConfig, model: str) -> Any:
        modules = self._load_modules()
        key = (config.strategy, config.size, config.overlap, model)
        index = self._indexes.get(key)
        if index is None:
            pages = modules["read_corpus"](self.corpus_path)
            chunks = modules["chunk_pages"](
                pages,
                strategy=config.strategy,
                size=config.size,
                overlap=config.overlap,
            )
            embedder = modules["TextEmbedding"](model_name=model)
            index = modules["HybridIndex"](chunks, embedder=embedder)
            self._indexes[key] = index
        return index

    def answer(
        self, question: str, *, config: RagVersionConfig, model: str
    ) -> dict[str, Any]:
        index = self._index_for(config, model)
        answerer = self._modules["ExtractiveAnswerer"](
            index, min_overlap=config.min_overlap, k=config.k
        )
        result = answerer.answer(question)
        return {
            "outcome": "refused" if result.refused else "answered",
            "answer": result.text,
            "citations": list(result.citations),
            "overlap": round(float(result.overlap), 6),
        }


class RagWorkloadRunner:
    """Runner protocol adapter that executes one golden question per run."""

    def __init__(
        self,
        repository: Any,
        *,
        settings: Settings | None = None,
        evaluator: Any | None = None,
    ) -> None:
        self.repo = repository
        self.settings = settings or Settings()
        if evaluator is None:
            evaluator = get_rag_evaluator(self.settings)
        self.evaluator = evaluator

    @staticmethod
    def _normalize_result(raw: Any, *, version: str) -> dict[str, Any]:
        if not isinstance(raw, Mapping):
            raise RunnerPermanentError(
                "rag evaluator returned a non-object result", code="rag_invalid_result"
            )
        outcome = raw.get("outcome")
        if outcome not in {"answered", "refused"}:
            raise RunnerPermanentError(
                f"rag evaluator returned invalid outcome {outcome!r}",
                code="rag_invalid_result",
            )
        answer = raw.get("answer", "")
        if not isinstance(answer, str):
            raise RunnerPermanentError(
                "rag evaluator answer must be a string", code="rag_invalid_result"
            )
        citations_raw = raw.get("citations", [])
        if not isinstance(citations_raw, (list, tuple)) or any(
            not isinstance(item, str) for item in citations_raw
        ):
            raise RunnerPermanentError(
                "rag evaluator citations must be a list of strings",
                code="rag_invalid_result",
            )
        overlap_raw = raw.get("overlap")
        if overlap_raw is not None:
            if (
                isinstance(overlap_raw, bool)
                or not isinstance(overlap_raw, (int, float))
                or not math.isfinite(float(overlap_raw))
            ):
                raise RunnerPermanentError(
                    "rag evaluator overlap must be a finite number or null",
                    code="rag_invalid_result",
                )
            overlap: float | None = float(overlap_raw)
        else:
            overlap = None
        return {
            "workload": RAG_WORKLOAD,
            "outcome": outcome,
            "answer": answer[:MAX_ANSWER_CHARS],
            "citations": [str(item) for item in citations_raw[:MAX_CITATIONS]],
            "overlap": overlap,
            "version": version,
        }

    def run(self, ctx: RunContext) -> dict[str, Any]:
        run = ctx.run
        if not run.agent_version_id:
            raise RunnerPermanentError(
                "run has no agent_version_id; the rag runner needs an immutable version",
                code="rag_version_missing",
            )
        version = self.repo.get_agent_version(run.agent_version_id)
        if version is None:
            raise RunnerPermanentError(
                f"agent version {run.agent_version_id} not found",
                code="rag_version_missing",
            )
        try:
            config = parse_rag_settings(version.settings)
        except RagConfigError as exc:
            raise RunnerPermanentError(str(exc), code="rag_config_invalid") from exc
        if not isinstance(version.model, str) or not version.model.strip():
            raise RunnerPermanentError(
                "agent version model must be a non-empty string",
                code="rag_config_invalid",
            )
        question = (run.input or {}).get("question")
        if not isinstance(question, str) or not question.strip():
            raise RunnerPermanentError(
                "run input.question must be a non-empty string", code="rag_input_invalid"
            )

        ctx.check_continue()
        try:
            raw = self.evaluator.answer(
                question, config=config, model=version.model
            )
        except RagEvaluatorUnavailable as exc:
            raise RunnerPermanentError(
                str(exc), code="rag_evaluator_unavailable"
            ) from exc
        except Exception as exc:  # noqa: BLE001 - map evaluator failures to run error
            raise RunnerPermanentError(
                f"rag workload failed: {type(exc).__name__}: {exc}",
                code="rag_workload_error",
            ) from exc
        ctx.check_continue()
        return self._normalize_result(raw, version=version.version)


__all__ = [
    "RAG_WORKLOAD",
    "RagConfigError",
    "RagEvaluatorUnavailable",
    "RagProjectEvaluator",
    "RagVersionConfig",
    "RagWorkloadRunner",
    "clear_evaluator_cache",
    "default_rag_project_path",
    "get_rag_evaluator",
    "parse_rag_settings",
]
