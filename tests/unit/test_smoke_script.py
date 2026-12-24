"""M5-T13 unit tests: compose smoke console checks."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_script():
    spec = importlib.util.spec_from_file_location(
        "smoke_script", ROOT / "scripts" / "smoke.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


smoke = load_script()

HTML = (
    '<!doctype html><html><head><script src="/config.js"></script></head>'
    '<body><div id="root"></div><script type="module" src="/assets/index-abc.js"></script>'
    "</body></html>"
)
CONFIG = (
    "window.__CONSOLE_CONFIG__ = {\n"
    '  apiBaseUrl: "/api",\n'
    '  apiToken: "",\n'
    "};\n"
)


def _responses(**overrides):
    responses = {
        "http://console.test/healthz": (200, "ok\n"),
        "http://console.test/": (200, HTML),
        "http://console.test/config.js": (200, CONFIG),
        "http://console.test/assets/index-abc.js": (200, "console.log('ok');\n"),
        "http://console.test/api/health/live": (200, '{"status":"ok"}'),
    }
    responses.update(overrides)
    return responses


def _fetch(responses):
    def fetch(url):
        if url not in responses:
            raise OSError(f"unexpected url {url}")
        return responses[url]

    return fetch


def test_check_console_passes_for_healthy_bundle_and_api_proxy():
    assert smoke.check_console("http://console.test", fetch=_fetch(_responses())) == []


def test_check_console_reports_config_bundle_and_proxy_failures():
    responses = _responses(
        **{
            "http://console.test/config.js": (
                200,
                'window.__CONSOLE_CONFIG__ = { apiBaseUrl: "/api", apiToken: "leaked" };',
            ),
            "http://console.test/assets/index-abc.js": (
                200,
                "const url = 'postgresql://agent:agent@postgres:5432/db';",
            ),
            "http://console.test/api/health/live": (503, "down"),
        }
    )
    failures = smoke.check_console("http://console.test", fetch=_fetch(responses))
    assert any("apiToken" in failure for failure in failures)
    assert any("postgres connection string" in failure for failure in failures)
    assert any("/api/health/live" in failure for failure in failures)


def test_check_console_handles_unreachable_console():
    def fetch(url):
        raise OSError("connection refused")

    failures = smoke.check_console("http://console.test", fetch=fetch)
    assert failures and "unreachable" in failures[0]
