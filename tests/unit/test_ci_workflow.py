"""M6-T05 unit tests: PR gates G1-G5 are explicit, bounded and deterministic."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def _workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def _steps(job: dict) -> list[dict]:
    return job["steps"]


def test_workflow_triggers_permissions_concurrency_and_job_timeouts():
    workflow = _workflow()
    triggers = workflow[True]  # YAML parses `on` as boolean true
    assert triggers["push"]["branches"] == ["main"]
    assert "pull_request" in triggers
    assert workflow["permissions"] == {"contents": "read"}
    assert "ci-" in workflow["concurrency"]["group"]
    assert workflow["concurrency"]["cancel-in-progress"] is True
    jobs = workflow["jobs"]
    for name in ("lint-test", "integration", "compose-smoke", "fast-regression"):
        assert name in jobs, f"missing PR gate job {name}"
        assert isinstance(jobs[name]["timeout-minutes"], int)
        assert jobs[name]["timeout-minutes"] <= 25
        assert jobs[name]["runs-on"] == "ubuntu-latest"


def test_g1_lints_tests_and_rejects_skipped_tests_as_pass():
    job = _workflow()["jobs"]["lint-test"]
    runs = "\n".join(step.get("run", "") for step in _steps(job))
    assert "ruff check src tests scripts" in runs
    assert 'pytest -m "not integration" --junitxml=junit.xml' in runs
    assert "ET.parse(\"junit.xml\")" in runs
    assert "skipped" in runs
    assert "npm run lint" in runs and "npm run typecheck" in runs
    assert "npm test" in runs and "npm run build" in runs
    assert "npm run e2e" in runs


def test_g2_integration_uses_postgres_16_and_redis_7_services():
    job = _workflow()["jobs"]["integration"]
    services = job["services"]
    assert services["postgres"]["image"] == "postgres:16"
    assert services["redis"]["image"] == "redis:7"
    runs = "\n".join(step.get("run", "") for step in _steps(job))
    assert "pytest -m integration" in runs
    assert "alembic upgrade head" in runs
    assert "sandbox" in [step.get("env", {}).get("RUNNER") for step in _steps(job)]


def test_g4_compose_smoke_builds_waits_runs_smoke_and_cleans_up():
    job = _workflow()["jobs"]["compose-smoke"]
    steps = _steps(job)
    runs = "\n".join(step.get("run", "") for step in steps)
    assert "docker compose up -d --build" in runs
    assert "/health/ready" in runs and "/healthz" in runs
    assert "scripts/smoke.py" in runs
    teardown = [step for step in steps if step.get("name") == "Tear down"][0]
    assert teardown["if"] == "always()"
    assert "docker compose down -v" in teardown["run"]


def test_g5_fast_regression_runs_snapshot_policy_and_diff_subset():
    job = _workflow()["jobs"]["fast-regression"]
    run = "\n".join(step.get("run", "") for step in _steps(job))
    for required in (
        'pytest -m "not integration"',
        "tests/unit/test_blob_store.py",
        "tests/unit/test_workspace_snapshot.py",
        "tests/unit/test_policy_engine.py",
        "tests/unit/test_policy_service.py",
        "tests/unit/test_diff_compare.py",
        "tests/unit/test_diff_worker.py",
        "tests/unit/test_rag_tools.py",
        "tests/adversarial/test_policy_matrix.py",
    ):
        assert required in run
    assert "load_test.py" not in run and "chaos" not in run, "G5 must stay fast, not heavy"
