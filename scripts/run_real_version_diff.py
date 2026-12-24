#!/usr/bin/env python3
"""Run the M5-T12 real two-version comparison through the public API (RAG workload).

Pre-registers the two `rag-banking-assistant` versions and the expected direction, creates
(or reuses) the full 150-question golden fixture set, posts a diff, waits for the diff worker,
then saves the persisted diff, per-case items and sample explanations as raw evidence.

Prerequisites:
- API + main worker (`RUNNER=rag`) + diff worker (`DIFF_WORKER_ENABLED=true`) are running
  against PostgreSQL/Redis; the worker has the `rag` extra installed and a sibling
  `02-rag-agent` checkout (or `RAG_PROJECT_PATH`).
- Run with `--base-url` and `--output reports/local/version_diff.json`.

Example:
    python scripts/run_real_version_diff.py --base-url http://127.0.0.1:8000 \
        --preregister reports/local/version_diff_preregistration.json \
        --output reports/local/version_diff.json
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent_platform.versions.contracts import (  # noqa: E402
    prompt_ref_for_text,
    version_config_hash,
)

AGENT_NAME = "rag-banking-assistant"
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
PROMPT_TEXT = (
    "Answer Vietnamese banking-policy questions from the retrieved policy corpus with "
    "citations; refuse when no document/product entity is named or lexical overlap with "
    "the best sentence is below the configured min_overlap."
)
PROMPT_REF = prompt_ref_for_text(PROMPT_TEXT)
FIXTURE_SET_NAME = "rag-golden-v2-all"
FIXTURE_ITEM_COUNT = 150

BASELINE_VERSION = "1.0.0"
CANDIDATE_VERSION = "1.1.0"
BASELINE_SETTINGS: dict[str, Any] = {
    "workload": AGENT_NAME,
    "chunking": {"strategy": "fixed", "size": 600, "overlap": 80},
    "retrieval_k": 5,
    "min_overlap": 0.3,
}
CANDIDATE_SETTINGS: dict[str, Any] = {**BASELINE_SETTINGS, "min_overlap": 0.95}
TOOLS: list[dict[str, str]] = []
DIFF_SETTINGS: dict[str, int] = {
    "concurrency": 4,
    "timeout_seconds": 60,
    "max_attempts": 1,
    "wait_timeout_seconds": 1200,
}

DELIBERATE_CHANGE = "min_overlap raised from 0.3 to 0.95 (stricter refusal overlap)"
EXPECTED_DIRECTION = (
    "Baseline (min_overlap 0.3) should answer the 120 answerable questions and refuse the "
    "30 unanswerable ones (matching the RAG project's m2-answer report). Candidate (0.95) "
    "should refuse a subset of previously answered questions, producing outcome_changed "
    "(answered -> refused) regressions; it must not turn unanswerable questions into "
    "answers. Latency, cost and tokens are not expected to improve; the extractive answerer "
    "makes no LLM calls, so cost/tokens stay unknown rather than zero."
)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def build_version_spec(version: str, settings: dict[str, Any]) -> dict[str, Any]:
    spec = {
        "version": version,
        "model": MODEL,
        "prompt_ref": PROMPT_REF,
        "tools": [dict(tool) for tool in TOOLS],
        "settings": settings,
    }
    spec["_config_hash"] = version_config_hash(
        version=version,
        model=MODEL,
        prompt_ref=PROMPT_REF,
        tools=[dict(tool) for tool in TOOLS],
        settings=settings,
    )
    return spec


def version_matches(existing: dict[str, Any], spec: dict[str, Any]) -> bool:
    return (
        existing.get("model") == spec["model"]
        and existing.get("prompt_ref") == spec["prompt_ref"]
        and existing.get("tools") == spec["tools"]
        and existing.get("settings") == spec["settings"]
    )


def outcome_matrix(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    counts: Counter[tuple[str, str]] = Counter()
    for item in items:
        if item.get("excluded_side") is not None:
            continue
        counts[
            (
                str(item.get("outcome_base") or "unknown"),
                str(item.get("outcome_candidate") or "unknown"),
            )
        ] += 1
    return [
        {"outcome_base": base, "outcome_candidate": candidate, "count": count}
        for (base, candidate), count in sorted(counts.items())
    ]


def select_explanation_refs(
    items: list[dict[str, Any]], *, regression_limit: int = 5
) -> list[str]:
    refs: list[str] = []

    def add(item: dict[str, Any]) -> None:
        ref = item.get("fixture_name") or item.get("fixture_id")
        if ref and ref not in refs:
            refs.append(str(ref))

    regressions = [item for item in items if item.get("flags")]
    for item in regressions[: max(regression_limit, 0)]:
        add(item)
    for item in items:
        if item.get("excluded_side") is not None:
            add(item)
            break
    for item in items:
        if not item.get("flags") and item.get("excluded_side") is None:
            add(item)
            break
    return refs


def _request(
    base_url: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    timeout: float = 20.0,
) -> tuple[int, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        base_url.rstrip("/") + path, data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
            return response.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"message": raw}
        return exc.code, parsed


def _require(status: int, body: Any, expected: set[int], label: str) -> Any:
    if status not in expected:
        raise RuntimeError(f"{label} failed: HTTP {status} {body}")
    return body


def ensure_fixture_set(base_url: str) -> tuple[dict[str, Any], bool]:
    status, listing = _request(base_url, "GET", "/fixture-sets")
    _require(status, listing, {200}, "list fixture sets")
    for item in listing.get("items", []):
        if (
            item.get("name") == FIXTURE_SET_NAME
            and item.get("source") == AGENT_NAME
            and item.get("item_count") == FIXTURE_ITEM_COUNT
        ):
            return item, False
    status, created = _request(
        base_url,
        "POST",
        "/fixture-sets",
        {
            "name": FIXTURE_SET_NAME,
            "generator": "rag_golden_set",
            "subset": "all",
        },
    )
    _require(status, created, {201}, "create fixture set")
    return created, True


def ensure_version(base_url: str, spec: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    payload = {key: spec[key] for key in ("version", "model", "prompt_ref", "tools", "settings")}
    agent = urllib.parse.quote(AGENT_NAME, safe="")
    status, body = _request(base_url, "POST", f"/agents/{agent}/versions", payload)
    if status == 201:
        return body, True
    if status == 409:
        status, listing = _request(base_url, "GET", f"/agents/{agent}/versions")
        _require(status, listing, {200}, "list agent versions")
        for item in listing.get("items", []):
            if item.get("version") == spec["version"]:
                if not version_matches(item, spec):
                    raise RuntimeError(
                        f"existing immutable version {AGENT_NAME}@{spec['version']} has "
                        "different config than this script; create a new version string"
                    )
                return item, False
        raise RuntimeError(
            f"version conflict for {AGENT_NAME}@{spec['version']} but it was not listed"
        )
    _require(status, body, {201}, "create agent version")
    raise AssertionError("unreachable")


def fetch_all_items(
    base_url: str, diff_id: str, *, page_limit: int = 100
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    offset = 0
    while True:
        query = urllib.parse.urlencode({"limit": page_limit, "offset": offset})
        status, page = _request(base_url, "GET", f"/diffs/{diff_id}/items?{query}")
        _require(status, page, {200}, "list diff items")
        rows = page.get("items", [])
        items.extend(rows)
        total = int(page.get("count", 0))
        offset += len(rows)
        if not rows or len(items) >= total or offset >= total:
            break
        if offset > 1_000_000:
            raise RuntimeError("diff items pagination did not terminate")
    return items


def build_preregistration(
    *,
    fixture_set: dict[str, Any],
    base_spec: dict[str, Any],
    candidate_spec: dict[str, Any],
    recorded_at: str | None = None,
) -> dict[str, Any]:
    return {
        "recorded_at": recorded_at or _utc_now(),
        "agent_name": AGENT_NAME,
        "fixture_set": {
            "name": fixture_set.get("name"),
            "source": fixture_set.get("source"),
            "item_count": fixture_set.get("item_count"),
            "hash": fixture_set.get("hash"),
        },
        "deliberate_change": DELIBERATE_CHANGE,
        "base": base_spec,
        "candidate": candidate_spec,
        "diff_settings": dict(DIFF_SETTINGS),
        "expected_direction": EXPECTED_DIRECTION,
        "decision_rule": (
            "A regression is counted only from persisted paired diff flags; 0 regressions "
            "would be reported as an honest negative, not retried for a different result."
        ),
    }


def _write_json(path: str | Path, payload: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def run(
    *,
    base_url: str,
    output: str | Path,
    preregister: str | Path | None = None,
    poll_interval: float = 0.5,
    timeout_seconds: float = 1800.0,
    regression_limit: int = 5,
) -> dict[str, Any]:
    started_wall = time.time()
    status, health = _request(base_url, "GET", "/health/ready")
    _require(status, health, {200}, "health ready")

    fixture_set, fixture_created = ensure_fixture_set(base_url)
    base_spec = build_version_spec(BASELINE_VERSION, BASELINE_SETTINGS)
    candidate_spec = build_version_spec(CANDIDATE_VERSION, CANDIDATE_SETTINGS)
    prereg = build_preregistration(
        fixture_set=fixture_set,
        base_spec=base_spec,
        candidate_spec=candidate_spec,
    )
    if preregister is not None:
        _write_json(preregister, prereg)

    base_version, base_created = ensure_version(base_url, base_spec)
    candidate_version, candidate_created = ensure_version(base_url, candidate_spec)

    status, created = _request(
        base_url,
        "POST",
        "/diffs",
        {
            "base_version_id": base_version["id"],
            "candidate_version_id": candidate_version["id"],
            "fixture_set_id": fixture_set["id"],
            "settings": DIFF_SETTINGS,
        },
    )
    _require(status, created, {202}, "create diff")
    diff_id = created["diff_id"]

    deadline = time.time() + timeout_seconds
    diff_doc: dict[str, Any] = {}
    while True:
        status, diff_doc = _request(base_url, "GET", f"/diffs/{diff_id}")
        _require(status, diff_doc, {200}, "get diff")
        if diff_doc.get("status") in {"succeeded", "failed"}:
            break
        if time.time() >= deadline:
            raise TimeoutError(f"diff {diff_id} did not finish in {timeout_seconds}s")
        time.sleep(poll_interval)

    items = fetch_all_items(base_url, diff_id)
    explanations = []
    for ref in select_explanation_refs(items, regression_limit=regression_limit):
        encoded = urllib.parse.quote(str(ref), safe="")
        status, explanation = _request(
            base_url, "GET", f"/diffs/{diff_id}/items/{encoded}"
        )
        explanations.append(_require(status, explanation, {200}, f"get item {ref}"))

    evidence = {
        "generated_at": _utc_now(),
        "agent_name": AGENT_NAME,
        "base_url": base_url,
        "health": health,
        "preregistration": prereg,
        "preregistration_path": str(preregister) if preregister is not None else None,
        "fixture_set": fixture_set,
        "fixture_set_created": fixture_created,
        "versions": {
            "base": base_version,
            "candidate": candidate_version,
            "base_created": base_created,
            "candidate_created": candidate_created,
        },
        "diff_id": diff_id,
        "diff": diff_doc,
        "summary": diff_doc.get("summary"),
        "provenance": diff_doc.get("provenance"),
        "regressions": diff_doc.get("regressions", []),
        "fixed_failures": diff_doc.get("fixed_failures", []),
        "exclusions": diff_doc.get("exclusions", []),
        "items": items,
        "items_count": len(items),
        "outcome_matrix": outcome_matrix(items),
        "explanations": explanations,
        "elapsed_seconds": round(time.time() - started_wall, 3),
    }
    _write_json(output, evidence)
    return evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run two real RAG versions as a diff.")
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:8000",
        help="platform API base URL (default: http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--output", default="reports/local/version_diff.json", help="raw evidence JSON"
    )
    parser.add_argument(
        "--preregister",
        default="reports/local/version_diff_preregistration.json",
        help="pre-run expectations JSON written before creating the diff ('' to skip)",
    )
    parser.add_argument("--poll-interval", type=float, default=0.5)
    parser.add_argument("--timeout", type=float, default=1800.0)
    parser.add_argument("--regression-samples", type=int, default=5)
    args = parser.parse_args(argv)

    evidence = run(
        base_url=args.base_url,
        output=args.output,
        preregister=args.preregister or None,
        poll_interval=args.poll_interval,
        timeout_seconds=args.timeout,
        regression_limit=args.regression_samples,
    )
    summary = evidence["summary"]
    print(
        json.dumps(
            {
                "diff_id": evidence["diff_id"],
                "status": evidence["diff"]["status"],
                "error_code": evidence["diff"].get("error_code"),
                "summary": summary,
                "outcome_matrix": evidence["outcome_matrix"],
                "items_count": evidence["items_count"],
                "explanations": len(evidence["explanations"]),
                "output": args.output,
                "elapsed_seconds": evidence["elapsed_seconds"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if evidence["diff"]["status"] == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
