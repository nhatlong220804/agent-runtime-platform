"""M5-T12 unit tests: thin rag-banking-assistant workload runner and config."""

from __future__ import annotations

from dataclasses import replace

import pytest

from agent_platform.config import Settings
from agent_platform.db.memory import InMemoryRepository
from agent_platform.domain.clock import FakeClock
from agent_platform.service.runs import RunService
from agent_platform.versions.service import VersionService
from agent_platform.worker.runner import RunContext, RunnerCancelled
from agent_platform.worker.worker import Worker
from agent_platform.workloads.rag import (
    RAG_WORKLOAD,
    RagConfigError,
    RagEvaluatorUnavailable,
    RagProjectEvaluator,
    RagVersionConfig,
    RagWorkloadRunner,
    parse_rag_settings,
)

PROMPT_REF = "sha256:" + "b" * 64
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
BASELINE = {
    "workload": RAG_WORKLOAD,
    "chunking": {"strategy": "fixed", "size": 600, "overlap": 80},
    "retrieval_k": 5,
    "min_overlap": 0.3,
}
CANDIDATE = {**BASELINE, "min_overlap": 0.95}


def _settings(**overrides) -> Settings:
    base = {
        "worker_id": "test-worker",
        "run_default_timeout_seconds": 30,
        "run_default_max_attempts": 3,
        "rag_project_path": "",
    }
    base.update(overrides)
    return Settings(**base)


def _setup(settings=None):
    settings = settings or _settings()
    repo = InMemoryRepository()
    clock = FakeClock()
    versions = VersionService(repo, clock)
    base = versions.create_version(
        agent_name="rag-banking-assistant",
        version="1.0.0",
        model=MODEL,
        prompt_ref=PROMPT_REF,
        tools=[],
        settings=BASELINE,
    )
    candidate = versions.create_version(
        agent_name="rag-banking-assistant",
        version="1.1.0",
        model=MODEL,
        prompt_ref=PROMPT_REF,
        tools=[],
        settings=CANDIDATE,
    )
    runs = RunService(repo, clock, settings)
    return repo, clock, settings, runs, base, candidate


def _run(runs: RunService, *, version_id, question: str, key: str):
    return runs.create_run(
        agent_name="rag-banking-assistant",
        agent_version="1.0.0",
        agent_version_id=version_id,
        input={"question": question},
        idempotency_key=key,
        timeout_seconds=30,
        max_attempts=1,
        trigger_type="diff",
    ).run


class FakeEvaluator:
    """Deterministic stand-in for the sibling RAG project's answerer."""

    def __init__(self, outcomes=None, *, error=None, raw_result=None) -> None:
        self.outcomes = outcomes or {}
        self.error = error
        self.raw_result = raw_result
        self.calls = []

    def answer(self, question: str, *, config: RagVersionConfig, model: str):
        self.calls.append((question, config, model))
        if self.error is not None:
            raise self.error
        if self.raw_result is not None:
            return self.raw_result
        outcome = self.outcomes.get(question, "answered")
        return {
            "outcome": outcome,
            "answer": f"answer for {question}",
            "citations": ["POL-001:p1:c0"],
            "overlap": 0.8 if outcome == "answered" else 0.2,
        }


def test_parse_rag_settings_defaults_and_overrides():
    assert parse_rag_settings({"workload": RAG_WORKLOAD}) == RagVersionConfig()
    parsed = parse_rag_settings(CANDIDATE)
    assert parsed == RagVersionConfig(
        strategy="fixed", size=600, overlap=80, k=5, min_overlap=0.95
    )
    heading = parse_rag_settings(
        {
            "workload": RAG_WORKLOAD,
            "chunking": {"strategy": "heading", "size": 300, "overlap": 40},
            "retrieval_k": 10,
            "min_overlap": 0,
        }
    )
    assert heading == RagVersionConfig(
        strategy="heading", size=300, overlap=40, k=10, min_overlap=0.0
    )


@pytest.mark.parametrize(
    "settings",
    [
        None,
        {},
        "rag-banking-assistant",
        {"workload": "other"},
        {"workload": RAG_WORKLOAD, "unknown": 1},
        {"workload": RAG_WORKLOAD, "chunking": "fixed"},
        {"workload": RAG_WORKLOAD, "chunking": {"strategy": "sentence"}},
        {"workload": RAG_WORKLOAD, "chunking": {"size": 0}},
        {"workload": RAG_WORKLOAD, "chunking": {"size": 100, "overlap": 100}},
        {"workload": RAG_WORKLOAD, "chunking": {"overlap": -1}},
        {"workload": RAG_WORKLOAD, "retrieval_k": 0},
        {"workload": RAG_WORKLOAD, "retrieval_k": 21},
        {"workload": RAG_WORKLOAD, "retrieval_k": True},
        {"workload": RAG_WORKLOAD, "min_overlap": -0.1},
        {"workload": RAG_WORKLOAD, "min_overlap": 1.1},
        {"workload": RAG_WORKLOAD, "min_overlap": True},
        {"workload": RAG_WORKLOAD, "min_overlap": "0.3"},
    ],
)
def test_parse_rag_settings_rejects_invalid_values(settings):
    with pytest.raises(RagConfigError):
        parse_rag_settings(settings)


def test_rag_runner_uses_version_settings_and_normalises_result():
    repo, clock, settings, runs, base, candidate = _setup()
    question = "Theo POL-012, hạn mức là bao nhiêu?"
    run = _run(runs, version_id=base.id, question=question, key="key-0001")
    evaluator = FakeEvaluator()
    runner = RagWorkloadRunner(repo, settings=settings, evaluator=evaluator)
    worker = Worker(repo, clock, settings, runner=runner)

    outcome = worker.process_run(run.id)

    assert outcome.outcome == "succeeded"
    final = repo.get_run(run.id)
    assert final.output == {
        "workload": RAG_WORKLOAD,
        "outcome": "answered",
        "answer": f"answer for {question}",
        "citations": ["POL-001:p1:c0"],
        "overlap": 0.8,
        "version": "1.0.0",
    }
    assert evaluator.calls == [(question, RagVersionConfig(), MODEL)]

    candidate_run = _run(runs, version_id=candidate.id, question=question, key="key-0002")
    evaluator.outcomes[question] = "refused"
    assert worker.process_run(candidate_run.id).outcome == "succeeded"
    assert repo.get_run(candidate_run.id).output["outcome"] == "refused"
    assert evaluator.calls[-1][1] == RagVersionConfig(min_overlap=0.95)


def test_rag_runner_output_is_bounded_and_validated():
    repo, clock, settings, runs, base, _candidate = _setup()
    run = _run(runs, version_id=base.id, question="q", key="key-0001")
    raw = {
        "outcome": "answered",
        "answer": "x" * 5000,
        "citations": [f"c{i}" for i in range(50)],
        "overlap": 0.5,
    }
    runner = RagWorkloadRunner(
        repo, settings=settings, evaluator=FakeEvaluator(raw_result=raw)
    )
    outcome = Worker(repo, clock, settings, runner=runner).process_run(run.id)
    assert outcome.outcome == "succeeded"
    output = repo.get_run(run.id).output
    assert len(output["answer"]) == 2000
    assert output["citations"] == [f"c{i}" for i in range(20)]

    invalid_run = _run(runs, version_id=base.id, question="q2", key="key-0002")
    runner = RagWorkloadRunner(
        repo,
        settings=settings,
        evaluator=FakeEvaluator(raw_result={"outcome": "maybe"}),
    )
    outcome = Worker(repo, clock, settings, runner=runner).process_run(invalid_run.id)
    assert outcome.outcome == "failed"
    assert repo.get_run(invalid_run.id).error_code == "rag_invalid_result"


def test_rag_runner_requires_version_reference_and_stored_version():
    repo, clock, settings, runs, base, _candidate = _setup()
    no_version = runs.create_run(
        agent_name="rag-banking-assistant",
        agent_version="1.0.0",
        input={"question": "q"},
        idempotency_key="k-no-version",
        timeout_seconds=30,
        max_attempts=1,
    ).run
    runner = RagWorkloadRunner(repo, settings=settings, evaluator=FakeEvaluator())
    worker = Worker(repo, clock, settings, runner=runner)
    assert worker.process_run(no_version.id).outcome == "failed"
    assert repo.get_run(no_version.id).error_code == "rag_version_missing"

    run = _run(runs, version_id=base.id, question="q", key="k-missing-version")
    repo._agent_versions.pop(base.id)
    assert worker.process_run(run.id).outcome == "failed"
    assert repo.get_run(run.id).error_code == "rag_version_missing"


def test_rag_runner_maps_config_input_and_evaluator_errors():
    repo, clock, settings, runs, base, candidate = _setup()
    evaluator = FakeEvaluator()
    runner = RagWorkloadRunner(repo, settings=settings, evaluator=evaluator)
    worker = Worker(repo, clock, settings, runner=runner)

    bad_version = VersionService(repo, clock).create_version(
        agent_name="rag-banking-assistant",
        version="9.9.9",
        model=MODEL,
        prompt_ref=PROMPT_REF,
        tools=[],
        settings={"workload": "unknown"},
    )
    bad_config_run = _run(runs, version_id=bad_version.id, question="q", key="k-bad-config")
    assert worker.process_run(bad_config_run.id).outcome == "failed"
    assert repo.get_run(bad_config_run.id).error_code == "rag_config_invalid"

    bad_input_run = _run(runs, version_id=base.id, question="", key="k-bad-input")
    assert worker.process_run(bad_input_run.id).outcome == "failed"
    assert repo.get_run(bad_input_run.id).error_code == "rag_input_invalid"

    unavailable_runner = RagWorkloadRunner(
        repo,
        settings=settings,
        evaluator=FakeEvaluator(error=RagEvaluatorUnavailable("missing deps")),
    )
    unavailable = _run(runs, version_id=base.id, question="q", key="k-unavailable")
    worker_unavailable = Worker(repo, clock, settings, runner=unavailable_runner)
    assert worker_unavailable.process_run(unavailable.id).outcome == "failed"
    assert repo.get_run(unavailable.id).error_code == "rag_evaluator_unavailable"

    crash_runner = RagWorkloadRunner(
        repo,
        settings=settings,
        evaluator=FakeEvaluator(error=RuntimeError("boom")),
    )
    crash = _run(runs, version_id=base.id, question="q", key="key-crash")
    worker_crash = Worker(repo, clock, settings, runner=crash_runner)
    assert worker_crash.process_run(crash.id).outcome == "failed"
    assert repo.get_run(crash.id).error_code == "rag_workload_error"

    assert candidate.version == "1.1.0"


def test_rag_runner_checks_cancellation_and_worker_builds_it_from_settings():
    repo, clock, settings, runs, base, _candidate = _setup()
    run = _run(runs, version_id=base.id, question="q", key="key-0001")
    runner = RagWorkloadRunner(repo, settings=settings, evaluator=FakeEvaluator())

    ctx = RunContext(
        run=run,
        clock=clock,
        check_continue=lambda: (_ for _ in ()).throw(RunnerCancelled()),
    )
    with pytest.raises(RunnerCancelled):
        runner.run(ctx)

    worker = Worker(repo, clock, replace(settings, runner="rag"))
    assert isinstance(worker.runner, RagWorkloadRunner)


def test_rag_project_evaluator_rejects_missing_project_without_heavy_imports(tmp_path):
    evaluator = RagProjectEvaluator(tmp_path / "does-not-exist")
    with pytest.raises(RagEvaluatorUnavailable):
        evaluator.answer("q", config=RagVersionConfig(), model=MODEL)


def test_rag_project_evaluator_is_reused_within_a_worker_process():
    from agent_platform.workloads import rag as rag_module

    rag_module.clear_evaluator_cache()
    settings = _settings(rag_project_path="C:/fake/rag-project")
    first = rag_module.get_rag_evaluator(settings)
    second = rag_module.get_rag_evaluator(settings)
    assert isinstance(first, RagProjectEvaluator)
    assert first is second
    other = rag_module.get_rag_evaluator(
        _settings(rag_project_path="C:/other/rag-project")
    )
    assert other is not first
    rag_module.clear_evaluator_cache()
    assert rag_module.get_rag_evaluator(settings) is not first


def test_settings_rag_project_path_env(monkeypatch):
    monkeypatch.delenv("RAG_PROJECT_PATH", raising=False)
    monkeypatch.delenv("RQ_SIMPLE_WORKER", raising=False)
    defaults = Settings.from_env()
    assert defaults.rag_project_path == ""
    assert defaults.rq_simple_worker is False
    monkeypatch.setenv("RAG_PROJECT_PATH", "/tmp/02-rag-agent")
    monkeypatch.setenv("RQ_SIMPLE_WORKER", "true")
    overridden = Settings.from_env()
    assert overridden.rag_project_path == "/tmp/02-rag-agent"
    assert overridden.rq_simple_worker is True
