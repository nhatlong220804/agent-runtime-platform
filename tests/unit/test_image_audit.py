"""M6-T02 unit tests: multi-stage, non-root, digest-pinned, secret-free images."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}\b")
SECRET_RE = re.compile(
    r"(password|passwd|secret|api[_-]?token|console_api_token|webhook_secrets|"
    r"private[_-]?key|postgres(?:ql)?://|redis://|agent:agent@)",
    re.IGNORECASE,
)


def _logical_lines(path: Path) -> list[str]:
    lines: list[str] = []
    current = ""
    for raw in path.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            current += stripped[:-1].rstrip() + " "
            continue
        current += stripped
        lines.append(current)
        current = ""
    if current:
        lines.append(current)
    return lines


def _stages(lines: list[str]) -> list[tuple[str, str, list[str]]]:
    """Return (base_ref, alias, instructions) per FROM stage."""
    stages: list[tuple[str, str, list[str]]] = []
    for line in lines:
        upper = line.upper()
        if upper.startswith("FROM "):
            parts = line.split()
            image = parts[1]
            alias = parts[3] if len(parts) >= 4 and parts[2].upper() == "AS" else ""
            stages.append((image, alias, []))
        elif stages:
            stages[-1][2].append(line)
    return stages


def _check_dockerfile(relative: str, expected_final_user: str, builder_alias: str):
    stages = _stages(_logical_lines(ROOT / relative))
    assert len(stages) >= 2, f"{relative} must be multi-stage"
    assert stages[0][0].startswith(("python:3.12-slim", "node:22-alpine"))
    assert stages[0][1] == builder_alias
    for image, _alias, _instructions in stages:
        assert DIGEST_RE.search(image), f"{relative}: base image {image} is not digest-pinned"

    final_image, _alias, final_instructions = stages[-1]
    assert "python:3.12-slim@sha256:" in final_image or "nginxinc/" in final_image
    users = [
        line.split(None, 1)[1].strip()
        for line in final_instructions
        if line.upper().startswith("USER ")
    ]
    assert users and users[-1] == expected_final_user, (
        f"{relative}: final USER must be {expected_final_user}"
    )

    instructions = [line for _image, _alias, block in stages for line in block]
    for line in instructions:
        upper = line.upper()
        assert not upper.startswith("ARG "), f"{relative}: build args are not used for secrets"
        assert "COPY . " not in line and not line.rstrip().endswith("COPY . ."), (
            f"{relative}: broad COPY of the build context is not allowed"
        )
        assert not (upper.startswith("ENV ") and SECRET_RE.search(line)), (
            f"{relative}: secret-like ENV baked into image: {line}"
        )
        copies_env = ".env" in line.lower() and upper.startswith("COPY ")
        assert not copies_env, f"{relative}: .env must not be copied: {line}"

    if builder_alias == "builder":
        final_block = " ".join(final_instructions)
        assert "COPY --from=builder /opt/venv /opt/venv" in final_block
        assert "pip install" not in final_block.lower()
        allowed_prefixes = ("COPY", "USER", "EXPOSE", "CMD", "ENV", "WORKDIR")
        runtime = [
            line
            for line in final_instructions
            if not line.upper().startswith(allowed_prefixes)
        ]
        assert not any("apt-get" in line or "pip " in line for line in runtime)
    else:
        final_block = " ".join(final_instructions)
        assert "COPY --from=build /app/dist /usr/share/nginx/html" in final_block
        assert "npm ci" not in final_block.lower()
        assert "npm run build" not in final_block.lower()
        assert "npm " not in final_block.lower()


def test_root_dockerfile_is_multistage_nonroot_pinned_and_layered():
    _check_dockerfile("Dockerfile", "10001:10001", "builder")


def test_console_dockerfile_is_multistage_nonroot_pinned_and_layered():
    _check_dockerfile("console/Dockerfile", "101:101", "build")


def test_compose_service_images_are_digest_pinned():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    local_builds = ("agent-platform:${APP_TAG:-dev}", "agent-platform-console:${APP_TAG:-dev}")
    for name, service in services.items():
        if name in ("postgres", "redis", "prometheus"):
            assert DIGEST_RE.search(service["image"]), (
                f"{name}: base image {service['image']} lacks @sha256 digest"
            )
        if "image" in service and service["image"] not in local_builds:
            assert DIGEST_RE.search(service["image"]), (
                f"{name}: image {service['image']} lacks @sha256 digest"
            )


def test_dockerignore_files_exclude_env_and_bulky_context():
    root_ignore = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for entry in (".env", ".env.*", "!.env.example", "console", "node_modules", "tests", "reports"):
        assert entry in root_ignore, f"root .dockerignore missing {entry}"
    console_ignore = (ROOT / "console" / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for entry in (".env", ".env.*", "node_modules", "dist", "e2e"):
        assert entry in console_ignore, f"console .dockerignore missing {entry}"
