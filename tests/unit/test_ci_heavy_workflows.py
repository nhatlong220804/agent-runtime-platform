"""M6-T06 unit tests: nightly summary script + G6/G7 workflow structure."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "nightly_summary_script", ROOT / "scripts" / "nightly_summary.py"
)
assert _spec and _spec.loader
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)
render_summary = _module.render_summary


def test_nightly_summary_lists_artifact_files(tmp_path):
    artifacts = tmp_path / "artifacts"
    (artifacts / "nested").mkdir(parents=True)
    (artifacts / "load.json").write_text("{}", encoding="utf-8")
    (artifacts / "nested" / "bench.json").write_text("[1, 2]", encoding="utf-8")
    summary = render_summary(
        artifacts, run_url="https://example/run/1", commit="abc123", ref="refs/heads/main"
    )
    assert "# Nightly heavy harness summary" in summary
    assert "`abc123`" in summary and "https://example/run/1" in summary
    assert "| `load.json` | 2 |" in summary
    assert "| `nested/bench.json` | 6 |" in summary
    assert "Artifact files: 2" in summary
    assert "no artifact files" not in summary


def test_nightly_summary_handles_empty_artifacts(tmp_path):
    summary = render_summary(tmp_path, run_url="", commit="", ref="")
    assert "Artifact files: 0" in summary
    assert "(no artifact files)" in summary


def _workflow(name: str) -> dict:
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))


def _on(workflow: dict) -> dict:
    return workflow.get("on", workflow.get(True))


def _runs(job: dict) -> str:
    return "\n".join(step.get("run", "") for step in job["steps"])


def test_nightly_workflow_is_scheduled_and_dispatchable_with_all_heavy_jobs():
    workflow = _workflow("nightly.yml")
    triggers = _on(workflow)
    assert "schedule" in triggers and triggers["schedule"][0]["cron"]
    assert "workflow_dispatch" in triggers
    assert workflow["permissions"] == {"contents": "read"}
    jobs = workflow["jobs"]
    for name in (
        "workspace-benchmark",
        "load-test",
        "chaos",
        "console-e2e",
        "summary",
    ):
        assert name in jobs, f"missing nightly job {name}"
        assert jobs[name]["timeout-minutes"] >= 10
    assert set(jobs["summary"]["needs"]) == {
        "workspace-benchmark",
        "load-test",
        "chaos",
        "console-e2e",
    }
    for job in jobs.values():
        uploads = [
            step
            for step in job["steps"]
            if str(step.get("uses", "")).startswith("actions/upload-artifact@")
        ]
        assert uploads, "every nightly job uploads evidence"
        assert any("if-no-files-found" in step.get("with", {}) for step in uploads)


def test_nightly_runs_full_benchmark_load_chaos_and_playwright():
    jobs = _workflow("nightly.yml")["jobs"]
    benchmark = _runs(jobs["workspace-benchmark"])
    assert "scripts/run_bench_matrix.py" in benchmark
    assert "--out-dir reports/local/nightly/benchmark" in benchmark
    load = _runs(jobs["load-test"])
    assert "docker compose up -d --build" in load
    assert "scripts/load_test.py" in load
    assert "--concurrency 30,50" in load
    chaos_job = jobs["chaos"]
    chaos = _runs(chaos_job)
    assert "--scale worker=2" in chaos
    assert "scripts/chaos_worker.py" in chaos
    assert "scripts/chaos_resilience.py" in chaos
    assert "--project agent-platform" in chaos
    teardown = [step for step in chaos_job["steps"] if step.get("name") == "Tear down"][0]
    assert teardown["if"] == "always()" and "docker compose down -v" in teardown["run"]
    e2e = _runs(jobs["console-e2e"])
    assert "npm ci" in e2e and "npx playwright install --with-deps chromium" in e2e
    assert "npm run build" in e2e and "npm run e2e" in e2e
    assert e2e.index("npm run build") < e2e.index("npm run e2e")
    summary = _runs(jobs["summary"])
    assert "actions/download-artifact@" in "\n".join(
        str(step.get("uses", "")) for step in jobs["summary"]["steps"]
    )
    assert "scripts/nightly_summary.py" in summary
    assert "GITHUB_STEP_SUMMARY" in summary


def test_release_workflow_builds_tagged_images_and_creates_release_from_tag():
    workflow = _workflow("release.yml")
    triggers = _on(workflow)
    assert triggers["push"]["tags"] == ["v*"]
    assert "workflow_dispatch" in triggers
    assert workflow["permissions"] == {"contents": "write"}
    job = workflow["jobs"]["release"]
    assert job["timeout-minutes"] <= 45
    runs = _runs(job)
    assert "reports/final_verification.md" in runs and "reports/release_review.md" in runs
    assert 'docker build -t "agent-platform:${GITHUB_REF_NAME}" .' in runs
    assert 'docker build -t "agent-platform-console:${GITHUB_REF_NAME}" console' in runs
    assert "docker save" in runs and "sha256sum" in runs
    assert "gh release create" in runs and "--notes-file" in runs
    create_step = [step for step in job["steps"] if step.get("name") == "Create GitHub release"][0]
    assert "refs/tags/v" in create_step["if"]
    assert "github.event_name == 'push'" in create_step["if"]
    assert "GH_TOKEN" in create_step["env"]
    uploads = [
        step
        for step in job["steps"]
        if str(step.get("uses", "")).startswith("actions/upload-artifact@")
    ]
    assert uploads and "dist/" in uploads[0]["with"]["path"]


def test_all_workflows_use_read_only_or_scoped_tokens_and_no_pull_request_target():
    for path in (ROOT / ".github" / "workflows").glob("*.yml"):
        workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
        triggers = workflow.get("on", workflow.get(True))
        assert "pull_request_target" not in triggers, path.name
        assert "permissions" in workflow, f"{path.name} must declare permissions"
