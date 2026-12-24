"""M6-T01 unit tests: final compose stack contract (services, jobs, health, profiles, volumes)."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def _load_yaml(relative: str) -> dict:
    return yaml.safe_load((ROOT / relative).read_text(encoding="utf-8"))


def test_final_compose_has_services_migrate_job_healthchecks_and_volumes():
    data = _load_yaml("docker-compose.yml")
    services = data["services"]

    assert {
        "postgres",
        "redis",
        "migrate",
        "workspace-init",
        "api",
        "worker",
        "diff-worker",
        "console",
        "prometheus",
    } <= set(services)
    assert services["migrate"]["command"] == ["alembic", "upgrade", "head"]
    assert services["migrate"]["restart"] == "no"
    assert services["migrate"]["depends_on"]["postgres"]["condition"] == "service_healthy"

    for name in ("postgres", "redis", "api", "worker", "diff-worker", "console"):
        assert "healthcheck" in services[name], f"{name} needs a healthcheck"

    api_health = " ".join(str(part) for part in services["api"]["healthcheck"]["test"])
    assert "/health/ready" in api_health
    console_health = " ".join(str(part) for part in services["console"]["healthcheck"]["test"])
    assert "http://127.0.0.1:8080/healthz" in console_health
    assert services["api"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
    assert services["api"]["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert services["api"]["depends_on"]["redis"]["condition"] == "service_healthy"

    for name in ("worker", "diff-worker"):
        service = services[name]
        assert service["healthcheck"]["test"] == [
            "CMD",
            "python",
            "-m",
            "agent_platform.worker.healthcheck",
        ]
        assert service["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
        assert (
            service["depends_on"]["workspace-init"]["condition"]
            == "service_completed_successfully"
        )
        assert service["depends_on"]["postgres"]["condition"] == "service_healthy"
        assert service["depends_on"]["redis"]["condition"] == "service_healthy"
    init = services["workspace-init"]
    assert init["user"] == "0:0" and init["restart"] == "no"
    assert "chown -R 10001:10001 /data/workspace" in " ".join(str(x) for x in init["command"])
    assert any("workspace:/data/workspace" in mount for mount in init["volumes"])
    assert services["worker"]["environment"]["HEALTHCHECK_QUEUE"] == "runs"
    assert services["diff-worker"]["environment"]["HEALTHCHECK_QUEUE"] == "diffs"
    assert services["diff-worker"]["environment"]["DIFF_WORKER_ENABLED"] == "true"

    volumes = data["volumes"]
    for volume in ("pgdata", "redisdata", "workspace", "prometheusdata"):
        assert volume in volumes, f"named volume {volume} missing"
    assert any(
        "pgdata:/var/lib/postgresql/data" in mount
        for mount in services["postgres"]["volumes"]
    )
    assert any("redisdata:/data" in mount for mount in services["redis"]["volumes"])
    assert any("workspace:/data/workspace" in mount for mount in services["worker"]["volumes"])
    assert services["worker"]["environment"]["STORE_DIR"] == "/data/workspace"
    assert "redis-server" in " ".join(str(x) for x in services["redis"].get("command", []))
    assert "appendonly" in " ".join(str(x) for x in services["redis"].get("command", []))


def test_final_compose_prometheus_is_opt_in_profile_scraping_api_metrics():
    data = _load_yaml("docker-compose.yml")
    prometheus = data["services"]["prometheus"]
    assert prometheus.get("profiles") == ["prometheus"]
    assert prometheus["depends_on"]["api"]["condition"] == "service_healthy"
    assert any(
        "prometheusdata:/prometheus" in mount for mount in prometheus.get("volumes", [])
    )

    config = _load_yaml("deploy/prometheus/prometheus.yml")
    targets = [
        target
        for scrape in config["scrape_configs"]
        for static in scrape["static_configs"]
        for target in static["targets"]
    ]
    assert "api:8000" in targets
    assert any(
        scrape.get("metrics_path", "/metrics") == "/metrics"
        for scrape in config["scrape_configs"]
    )


def test_compose_app_and_console_images_share_app_tag_for_rollback():
    data = _load_yaml("docker-compose.yml")
    services = data["services"]
    app_image = "agent-platform:${APP_TAG:-dev}"
    for name in ("migrate", "workspace-init", "api", "worker", "diff-worker"):
        assert services[name]["image"] == app_image, name
    assert services["console"]["image"] == "agent-platform-console:${APP_TAG:-dev}"
    assert services["postgres"]["image"].startswith("postgres:16-alpine@sha256:")
    assert (ROOT / "Makefile").read_text(encoding="utf-8").count("rollback:") >= 1
    task = (ROOT / "task.ps1").read_text(encoding="utf-8")
    assert '"rollback"' in task and "APP_TAG" in task


def test_gitattributes_pins_lf_for_shell_scripts():
    attrs = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in attrs.splitlines()


def test_final_compose_long_running_services_restart_unless_stopped():
    services = _load_yaml("docker-compose.yml")["services"]
    for name in ("postgres", "redis", "api", "worker", "diff-worker", "console"):
        assert services[name].get("restart") == "unless-stopped", name
