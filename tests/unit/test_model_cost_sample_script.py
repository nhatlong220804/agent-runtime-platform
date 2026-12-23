from __future__ import annotations

import importlib.util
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


cost_mod = _load_script("model_cost_sample_script", "model_cost_sample.py")


def _by_name(sample):
    return {scenario["name"]: scenario for scenario in sample["scenarios"]}


def test_model_cost_sample_is_deterministic_and_exact_inside_budget():
    first = cost_mod.build_model_cost_sample()
    second = cost_mod.build_model_cost_sample()
    assert first == second
    assert first["pricing"]["version"] == "v1"
    scenarios = _by_name(first)
    assert set(scenarios) == {
        "inside_budget",
        "precheck_refuse_tokens_in",
        "precheck_refuse_output_tokens",
        "precheck_refuse_cost",
        "post_overrun_tokens_out",
        "post_overrun_cost",
        "tokens_unknown_missing",
        "tokens_unknown_partial",
    }
    inside = scenarios["inside_budget"]
    assert inside["result"]["outcome"] == "succeeded"
    assert inside["result"]["called"] is True
    assert inside["result"]["text"] == "ok"
    assert inside["result"]["cost_usd"] == "0.100000"
    assert inside["model_call"]["pricing_version"] == "v1"
    assert inside["model_call"]["prompt_tokens"] == 60
    assert inside["model_call"]["completion_tokens"] == 20
    assert inside["model_call"]["cost_usd"] == "0.100000"
    assert inside["model_call"]["tokens_unknown"] is False
    assert inside["budget"] == {
        "tokens_in_used": 60,
        "tokens_out_used": 20,
        "cost_used_usd": "0.100000",
        "overruns": 0,
    }


def test_model_cost_sample_precheck_overrun_and_unknown_accounting():
    scenarios = _by_name(cost_mod.build_model_cost_sample())
    for name, detail in (
        ("precheck_refuse_tokens_in", "tokens_in_limit"),
        ("precheck_refuse_output_tokens", "tokens_out_limit"),
        ("precheck_refuse_cost", "cost_limit_usd"),
    ):
        item = scenarios[name]
        assert item["result"]["outcome"] == "budget_exceeded"
        assert item["result"]["called"] is False
        assert item["result"]["overrun"] is False
        assert item["result"]["detail"] == detail
        assert item["result"]["cost_usd"] is None
        assert item["provider"]["calls"] == 0
        assert item["budget"]["tokens_in_used"] == 0
        assert item["budget"]["tokens_out_used"] == 0
        assert item["budget"]["cost_used_usd"] == "0.000000"
        assert item["budget"]["overruns"] == 0
        assert item["model_call"]["tokens_unknown"] is False
        assert item["model_call"]["cost_usd"] is None

    for name, detail in (
        ("post_overrun_tokens_out", "tokens_out_limit"),
        ("post_overrun_cost", "cost_limit_usd"),
    ):
        item = scenarios[name]
        assert item["result"]["outcome"] == "budget_exceeded"
        assert item["result"]["called"] is True
        assert item["result"]["overrun"] is True
        assert item["result"]["detail"] == detail
        assert item["result"]["text"] is None
        assert item["result"]["cost_usd"] == "0.200000"
        assert item["model_call"]["pricing_version"] == "v1"
        assert item["model_call"]["outcome"] == "budget_exceeded"
        assert item["budget"]["tokens_in_used"] == 80
        assert item["budget"]["tokens_out_used"] == 60
        assert item["budget"]["cost_used_usd"] == "0.200000"
        assert item["budget"]["overruns"] == 1

    for name, text in (
        ("tokens_unknown_missing", "unmetered"),
        ("tokens_unknown_partial", "partial"),
    ):
        item = scenarios[name]
        assert item["result"]["outcome"] == "tokens_unknown"
        assert item["result"]["called"] is True
        assert item["result"]["overrun"] is False
        assert item["result"]["text"] == text
        assert item["result"]["cost_usd"] is None
        assert item["result"]["tokens_unknown"] is True
        assert item["model_call"]["outcome"] == "tokens_unknown"
        assert item["model_call"]["cost_usd"] is None
        assert item["model_call"]["tokens_unknown"] is True
        assert item["model_call"]["pricing_version"] == "v1"
        assert item["budget"] == {
            "tokens_in_used": 0,
            "tokens_out_used": 0,
            "cost_used_usd": "0.000000",
            "overruns": 0,
        }
