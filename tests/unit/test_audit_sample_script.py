from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_script(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit_mod = load_script("audit_sample_script", "audit_sample.py")


def test_audit_sample_has_required_fields_and_no_raw_or_secret_data():
    sample = audit_mod.build_audit_sample()
    assert sample["run_id"]
    assert sample["attempt_token"]

    history = sample["tool_calls"]
    assert history["count"] == 3
    assert [item["step"] for item in history["items"]] == [1, 2, 3]
    assert [item["status"] for item in history["items"]] == [
        "succeeded",
        "denied",
        "awaiting_approval",
    ]
    first, second, third = history["items"]
    assert first["policy_rule_version"] == 1 and first["policy_effect"] == "allow"
    assert first["result_summary"]["status"] == "ok"
    assert second["reason_code"] == "schema_invalid"
    assert third["policy_effect"] == "require_approval"
    assert third["approval_id"]
    for item in history["items"]:
        assert "output" not in item and "data" not in item

    audit = sample["audit"]
    assert audit["count"] == 4
    actions = [event["action"] for event in audit["items"]]
    assert actions == [
        "tool.call",
        "tool.call",
        "tool.call",
        "approval.decide",
    ]
    for event in audit["items"]:
        for field in (
            "actor",
            "run_id",
            "attempt_token",
            "action",
            "tool_name",
            "tool_version",
            "decision",
            "reason_code",
        ):
            assert field in event
        assert event["run_id"] == sample["run_id"]
        assert event["attempt_token"] == sample["attempt_token"]
    assert audit["items"][0]["decision"] == "allow"
    assert audit["items"][1]["reason_code"] == "schema_invalid"
    assert audit["items"][2]["decision"] == "require_approval"
    assert audit["items"][2]["reason_code"] == "approval_required"
    assert audit["items"][3]["actor"] == "alice"
    assert audit["items"][3]["decision"] == "approve"

    serialized = json.dumps(sample)
    assert "RAW-PAYLOAD" not in serialized
    assert "hunter2" not in serialized
    assert "Bearer " not in serialized
