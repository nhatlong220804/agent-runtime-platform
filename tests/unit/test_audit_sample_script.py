from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit_mod = _load_script("audit_sample_script_low", "audit_sample.py")


def test_audit_sample_is_deterministic_redacted_and_complete():
    first = audit_mod.build_audit_sample()
    second = audit_mod.build_audit_sample()
    assert first == second

    assert first["run_id"] and first["attempt_token"]
    history = first["tool_calls"]
    assert history["count"] == 3
    assert [item["step"] for item in history["items"]] == [1, 2, 3]
    assert [item["status"] for item in history["items"]] == [
        "succeeded",
        "denied",
        "awaiting_approval",
    ]
    assert history["items"][0]["policy_effect"] == "allow"
    assert history["items"][0]["policy_rule_version"] == 1
    assert history["items"][0]["result_summary"]["status"] == "ok"
    assert history["items"][1]["reason_code"] == "schema_invalid"
    assert history["items"][2]["policy_effect"] == "require_approval"
    assert history["items"][2]["approval_id"]

    audit = first["audit"]
    assert audit["count"] == 4
    assert [event["action"] for event in audit["items"]] == [
        "tool.call",
        "tool.call",
        "tool.call",
        "approval.decide",
    ]
    required = (
        "actor",
        "run_id",
        "attempt_token",
        "action",
        "tool_name",
        "tool_version",
        "decision",
        "reason_code",
    )
    for event in audit["items"]:
        for field in required:
            assert field in event
        assert event["run_id"] == first["run_id"]
        assert event["attempt_token"] == first["attempt_token"]
    assert audit["items"][0]["decision"] == "allow"
    assert audit["items"][1]["reason_code"] == "schema_invalid"
    assert audit["items"][2]["decision"] == "require_approval"
    assert audit["items"][2]["reason_code"] == "approval_required"
    assert audit["items"][3]["actor"] == "alice"
    assert audit["items"][3]["decision"] == "approve"

    serialized = json.dumps(first)
    assert "RAW-OUTPUT" not in serialized
    assert "hunter2" not in serialized
    assert "Bearer " not in serialized
