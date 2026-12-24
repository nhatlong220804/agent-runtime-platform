"""M6-T03/T04 unit tests: Kubernetes manifests are complete, hardened and pinned."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
K8S = ROOT / "deploy" / "k8s"
DIGEST_RE = __import__("re").compile(r"@sha256:[0-9a-f]{64}\b")


def _docs() -> dict[str, list[dict]]:
    by_kind: dict[str, list[dict]] = {}
    files = [
        "namespace.yaml",
        "configmap.yaml",
        "postgres.yaml",
        "redis.yaml",
        "migrate-job.yaml",
        "api.yaml",
        "worker.yaml",
        "console.yaml",
    ]
    for name in files:
        for doc in yaml.safe_load_all((K8S / name).read_text(encoding="utf-8")):
            if doc:
                by_kind.setdefault(doc["kind"], []).append(doc)
    return by_kind


def _find(docs: dict[str, list[dict]], kind: str, name: str) -> dict:
    for doc in docs.get(kind, []):
        if doc["metadata"]["name"] == name:
            return doc
    raise AssertionError(f"{kind}/{name} not found")


def test_kustomization_lists_all_resources_and_example_secret_only():
    kustomization = yaml.safe_load((K8S / "kustomization.yaml").read_text(encoding="utf-8"))
    for resource in (
        "namespace.yaml",
        "configmap.yaml",
        "postgres.yaml",
        "redis.yaml",
        "migrate-job.yaml",
        "api.yaml",
        "worker.yaml",
        "console.yaml",
    ):
        assert resource in kustomization["resources"]
    secret_generators = kustomization["secretGenerator"]
    assert secret_generators == [
        {"name": "agent-platform-secrets", "envs": ["secret.env.example"]}
    ]
    assert not list(K8S.glob("secret.yaml")), "real Secret must not be committed"
    example = (K8S / "secret.env.example").read_text(encoding="utf-8")
    assert "Development-only" in example and "DATABASE_URL=" in example
    assert "API_TOKEN" not in example


def test_workloads_have_probes_resources_and_nonroot_security_context():
    docs = _docs()
    for kind, name in (
        ("Deployment", "api"),
        ("Deployment", "worker"),
        ("Deployment", "diff-worker"),
        ("Deployment", "console"),
    ):
        pod = _find(docs, kind, name)["spec"]["template"]["spec"]
        assert pod["securityContext"]["runAsNonRoot"] is True
        assert pod["securityContext"]["seccompProfile"]["type"] == "RuntimeDefault"
        container = pod["containers"][0]
        assert container["securityContext"]["allowPrivilegeEscalation"] is False
        assert "ALL" in container["securityContext"]["capabilities"]["drop"]
        assert container["resources"]["requests"] and container["resources"]["limits"]
        assert "readinessProbe" in container and "livenessProbe" in container
        assert container["image"].startswith("agent-platform")
        assert container["imagePullPolicy"] == "IfNotPresent"
    # Persistent workloads keep their hardening too.
    for kind, name in (("StatefulSet", "postgres"), ("StatefulSet", "redis")):
        container = _find(docs, kind, name)["spec"]["template"]["spec"]["containers"][0]
        assert container["resources"]["requests"] and container["resources"]["limits"]
        assert "readinessProbe" in container and "livenessProbe" in container
        assert DIGEST_RE.search(container["image"])


def test_api_console_and_worker_probe_paths_match_application_contract():
    docs = _docs()
    api = _find(docs, "Deployment", "api")["spec"]["template"]["spec"]["containers"][0]
    assert api["readinessProbe"]["httpGet"]["path"] == "/health/ready"
    assert api["livenessProbe"]["httpGet"]["path"] == "/health/live"
    assert "startupProbe" in api
    assert api["securityContext"]["readOnlyRootFilesystem"] is True
    console = _find(docs, "Deployment", "console")["spec"]["template"]["spec"]["containers"][0]
    assert console["readinessProbe"]["httpGet"]["path"] == "/healthz"
    assert console["ports"][0]["containerPort"] == 8080
    # Console entrypoint writes config.js and nginx writes caches; recorded as not read-only.
    assert console["securityContext"]["readOnlyRootFilesystem"] is False
    for name, queue in (("worker", "runs"), ("diff-worker", "diffs")):
        pod = _find(docs, "Deployment", name)["spec"]["template"]["spec"]
        container = pod["containers"][0]
        probe = container["livenessProbe"]["exec"]["command"]
        assert probe == ["python", "-m", "agent_platform.worker.healthcheck"]
        env = {item["name"]: item["value"] for item in container["env"]}
        assert env["HEALTHCHECK_QUEUE"] == queue
        assert pod["securityContext"]["fsGroup"] == 10001
        assert container["securityContext"]["readOnlyRootFilesystem"] is True
        assert any(
            mount["mountPath"] == "/data/workspace" for mount in container["volumeMounts"]
        )
        assert pod["initContainers"][0]["name"] == "wait-for-migration"


def test_migrate_job_runs_alembic_once_and_waits_for_postgres():
    job = _find(_docs(), "Job", "migrate")
    assert job["spec"]["backoffLimit"] == 3
    pod = job["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "Never"
    assert pod["containers"][0]["command"] == ["alembic", "upgrade", "head"]
    assert pod["containers"][0]["securityContext"]["readOnlyRootFilesystem"] is True
    init = pod["initContainers"][0]
    assert init["name"] == "wait-for-postgres"
    assert "postgres" in " ".join(init["command"])


def test_statefulsets_use_persistent_storage_and_services_resolve():
    docs = _docs()
    for name, volume, size in (
        ("postgres", "pgdata", "1Gi"),
        ("redis", "redisdata", "512Mi"),
    ):
        sts = _find(docs, "StatefulSet", name)
        assert sts["spec"]["serviceName"] == name
        claim = sts["spec"]["volumeClaimTemplates"][0]
        assert claim["metadata"]["name"] == volume
        assert claim["spec"]["resources"]["requests"]["storage"] == size
        service = _find(docs, "Service", name)
        assert service["spec"]["ports"][0]["port"] in (5432, 6379)
    for name in ("api", "console"):
        assert _find(docs, "Service", name)["spec"]["selector"]["app.kubernetes.io/name"] == name
    assert _find(docs, "PersistentVolumeClaim", "workspace")["spec"]["resources"]["requests"][
        "storage"
    ] == "1Gi"
