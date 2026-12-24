"""M5-T03 unit tests: canonical fixture hashes and RAG golden-set loader."""

from __future__ import annotations

import hashlib
import json

import pytest

from agent_platform.domain.errors import InvalidRequest
from agent_platform.domain.fingerprint import canonical_json
from agent_platform.fixtures.contracts import (
    FixtureInput,
    fixture_payload_hash,
    fixture_set_hash,
)
from agent_platform.fixtures.loader import (
    DEFAULT_GOLDEN_PATH,
    GOLDEN_SOURCE,
    golden_snapshot_sha256,
    load_golden_fixtures,
)

SNAPSHOT_SHA256 = "e434d01cc65e482eeb8712b9927b8d03333c065974c293741e52abc4c88df0bb"


def _read_rows():
    return [
        json.loads(line)
        for line in DEFAULT_GOLDEN_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def test_vendored_golden_snapshot_is_documented_150_question_v2_set():
    assert DEFAULT_GOLDEN_PATH.exists()
    assert DEFAULT_GOLDEN_PATH.name == "rag_banking_golden_v2.jsonl"
    assert golden_snapshot_sha256() == SNAPSHOT_SHA256
    rows = _read_rows()
    assert len(rows) == 150
    fixtures = load_golden_fixtures("all")
    assert len(fixtures) == 150
    assert [item.name for item in fixtures[:2]] == ["q-001", "q-002"]
    assert fixtures[-1].name == "q-150"
    assert fixtures[0].payload == rows[0]
    assert fixtures[-1].payload == rows[-1]
    assert all(isinstance(item.payload.get("question"), str) for item in fixtures)
    assert GOLDEN_SOURCE == "rag-banking-assistant"


def test_golden_subsets_are_deterministic():
    smoke = load_golden_fixtures("smoke")
    assert [item.name for item in smoke] == [
        "q-001",
        "q-003",
        "q-006",
        "q-013",
        "q-016",
    ]
    assert [item.payload["type"] for item in smoke] == [
        "unanswerable",
        "amount",
        "amount",
        "days",
        "days",
    ]
    assert smoke == load_golden_fixtures("smoke")

    dev = load_golden_fixtures("dev")
    held = load_golden_fixtures("held-out")
    answerable = load_golden_fixtures("answerable")
    unanswerable = load_golden_fixtures("unanswerable")
    assert len(dev) == 120
    assert len(held) == 30
    assert len(answerable) == 120
    assert len(unanswerable) == 30
    assert all(item.payload["split"] == "dev" for item in dev)
    assert all(item.payload["split"] == "held-out" for item in held)
    assert all(item.payload["type"] != "unanswerable" for item in answerable)
    assert all(item.payload["type"] == "unanswerable" for item in unanswerable)
    # Subsets keep the full-file fixture name.
    assert [item.name for item in dev[:2]] == ["q-002", "q-003"]


def test_loader_accepts_explicit_path_and_rejects_bad_golden_files(tmp_path, monkeypatch):
    path = tmp_path / "custom.jsonl"
    rows = [
        {"question": "What is the fee?", "answer_hint": "5"},
        {"question": "Out of scope?", "type": "unanswerable"},
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    loaded = load_golden_fixtures("all", path=path)
    assert [(item.name, item.payload) for item in loaded] == [
        ("q-001", rows[0]),
        ("q-002", rows[1]),
    ]
    assert golden_snapshot_sha256(path) == hashlib.sha256(path.read_bytes()).hexdigest()
    assert load_golden_fixtures("smoke", path=path) == loaded
    monkeypatch.setenv("RAG_GOLDEN_PATH", str(path))
    assert load_golden_fixtures("all") == loaded

    missing = load_golden_fixtures("all", path=tmp_path / "missing.jsonl")
    assert missing == []

    for content in (
        "not json\n",
        "[]\n",
        '{"answer_hint": "no question"}\n',
        '{"question": "   "}\n',
    ):
        bad = tmp_path / "bad.jsonl"
        bad.write_text(content, encoding="utf-8")
        with pytest.raises(InvalidRequest):
            load_golden_fixtures("all", path=bad)

    with pytest.raises(InvalidRequest):
        load_golden_fixtures("no-such-subset")


def test_fixture_and_set_hashes_change_iff_items_change():
    first = FixtureInput(name="q-001", payload={"question": "fee?", "gold": ["POL-1:p1"]})
    second = FixtureInput(name="q-002", payload={"question": "limit?", "gold": []})
    assert fixture_payload_hash(first.payload) == hashlib.sha256(
        canonical_json(first.payload).encode("utf-8")
    ).hexdigest()
    assert fixture_payload_hash(first.payload) != fixture_payload_hash(second.payload)

    digest = fixture_set_hash([first, second])
    assert len(digest) == 64
    expected_items = [
        {"name": "q-001", "payload": first.payload},
        {"name": "q-002", "payload": second.payload},
    ]
    assert digest == hashlib.sha256(
        canonical_json(expected_items).encode("utf-8")
    ).hexdigest()

    # Item order does not change the set hash.
    assert fixture_set_hash([second, first]) == digest
    # Any item name or payload change changes the set hash.
    assert fixture_set_hash([first]) != digest
    assert fixture_set_hash(
        [
            FixtureInput(name="q-001", payload={**first.payload, "gold": ["other"]}),
            second,
        ]
    ) != digest
    assert fixture_set_hash([FixtureInput(name="q-003", payload=first.payload), second]) != digest
    assert fixture_set_hash(
        [first, FixtureInput(name="q-002", payload={"question": "limit?"})]
    ) != digest
    # Reordered object keys inside a payload do not change payload or set hashes.
    reordered = FixtureInput(
        name="q-001", payload={"gold": ["POL-1:p1"], "question": "fee?"}
    )
    assert fixture_payload_hash(reordered.payload) == fixture_payload_hash(first.payload)
    assert fixture_set_hash([reordered, second]) == digest
