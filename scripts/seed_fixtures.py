#!/usr/bin/env python3
"""Seed a fixture set from the RAG project's golden question set (M5-T03).

Source file: sibling `projects/02-rag-agent/eval/golden.jsonl` (golden v2, 150 questions).
The loader's default snapshot is `src/agent_platform/fixtures/data/rag_banking_golden_v2.jsonl`
(verbatim LF-normalized copy, SHA-256
`e434d01cc65e482eeb8712b9927b8d03333c065974c293741e52abc4c88df0bb`). Override with `--path` or
`RAG_GOLDEN_PATH`-style explicit path. Seeding is idempotent by fixture-set content hash: if a
set with the same hash already exists it is returned (`created: false`).

Examples:
    python scripts/seed_fixtures.py --dry-run --subset smoke
    python scripts/seed_fixtures.py --subset all --name rag-golden-v2
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from agent_platform.config import Settings  # noqa: E402
from agent_platform.db.repository import SqlRepository, make_engine, make_session_factory  # noqa: E402
from agent_platform.domain.clock import Clock, SystemClock  # noqa: E402
from agent_platform.fixtures.contracts import fixture_set_hash  # noqa: E402
from agent_platform.fixtures.loader import (  # noqa: E402
    GOLDEN_SOURCE,
    load_golden_fixtures,
)
from agent_platform.fixtures.service import FixtureSetService  # noqa: E402


def build_seed_plan(
    *, subset: str = "all", name: str = "rag-golden-v2", path: str | Path | None = None
) -> dict[str, Any]:
    fixtures = load_golden_fixtures(subset, path=path)
    if not fixtures:
        raise ValueError("golden fixture set is empty")
    return {
        "name": name,
        "source": GOLDEN_SOURCE,
        "subset": subset,
        "item_count": len(fixtures),
        "hash": fixture_set_hash(fixtures),
        "sample_names": [fixture.name for fixture in fixtures[:5]],
    }


def seed_fixture_set(
    repo: Any,
    *,
    name: str = "rag-golden-v2",
    subset: str = "all",
    path: str | Path | None = None,
    clock: Clock | None = None,
) -> dict[str, Any]:
    plan = build_seed_plan(subset=subset, name=name, path=path)
    existing = repo.find_fixture_set_by_hash(plan["hash"])
    if existing is not None:
        return {"created": False, "fixture_set": existing}
    fixtures = load_golden_fixtures(subset, path=path)
    items = [{"name": fixture.name, "payload": fixture.payload} for fixture in fixtures]
    service = FixtureSetService(repo, clock=clock)
    created = service.create_fixture_set(
        name=name, source=GOLDEN_SOURCE, items=items
    )
    return {"created": True, "fixture_set": created}


def _serialize(fixture_set: Any) -> dict[str, Any]:
    return {
        "id": fixture_set.id,
        "name": fixture_set.name,
        "source": fixture_set.source,
        "item_count": fixture_set.item_count,
        "hash": fixture_set.hash,
        "created_at": fixture_set.created_at.isoformat().replace("+00:00", "Z"),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed a fixture set from RAG golden data.")
    parser.add_argument("--name", default="rag-golden-v2")
    parser.add_argument("--subset", default="all")
    parser.add_argument("--path", default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    if args.dry_run:
        plan = build_seed_plan(subset=args.subset, name=args.name, path=args.path)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0

    settings = Settings.from_env()
    database_url = args.database_url or settings.database_url
    engine = make_engine(database_url)
    try:
        repo = SqlRepository(make_session_factory(engine))
        result = seed_fixture_set(
            repo,
            name=args.name,
            subset=args.subset,
            path=args.path,
            clock=SystemClock(),
        )
        print(
            json.dumps(
                {
                    "created": result["created"],
                    "fixture_set": _serialize(result["fixture_set"]),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
