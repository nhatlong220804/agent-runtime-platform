"""Fixture-set service: validate items, compute content hash, persist and paginate (M5-T03)."""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any

from ..config import Settings
from ..domain.clock import Clock, SystemClock
from ..domain.errors import InvalidRequest
from .contracts import (
    Fixture,
    FixtureInput,
    FixtureSet,
    fixture_payload_hash,
    fixture_set_hash,
)
from .errors import FixtureSetNotFound
from .loader import GOLDEN_SOURCE, load_golden_fixtures

MAX_FIXTURE_ITEMS = 5000
MAX_PAYLOAD_BYTES = 16_384
MAX_FIXTURE_NAME_LENGTH = 200
EXPLICIT_SOURCE = "explicit"
GOLDEN_GENERATOR = "rag_golden_set"
_ITEM_KEYS = frozenset({"name", "payload"})


class FixtureSetService:
    def __init__(
        self,
        repository: Any,
        clock: Clock | None = None,
        settings: Settings | None = None,
    ) -> None:
        self.repo = repository
        self.clock = clock or SystemClock()
        self.settings = settings or Settings()

    # -- validation -------------------------------------------------------

    def _validate_label(self, value: Any, *, label: str, max_length: int) -> str:
        if (
            not isinstance(value, str)
            or not value.strip()
            or len(value.strip()) > max_length
        ):
            raise InvalidRequest(
                f"{label} must be a non-empty string of at most {max_length} characters"
            )
        return value.strip()

    def _canonical_payload(self, payload: Any, *, name: str) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise InvalidRequest(f"fixture {name!r} payload must be a JSON object")
        try:
            encoded = json.dumps(
                payload,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
                allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise InvalidRequest(
                f"fixture {name!r} payload must be JSON-serializable: {exc}"
            ) from exc
        if len(encoded) > MAX_PAYLOAD_BYTES:
            raise InvalidRequest(
                f"fixture {name!r} payload must be at most "
                f"{MAX_PAYLOAD_BYTES} bytes of canonical JSON"
            )
        normalized = json.loads(encoded)
        if not isinstance(normalized, dict):
            raise InvalidRequest(f"fixture {name!r} payload must be a JSON object")
        return normalized

    def _normalize_items(self, items: Any) -> list[FixtureInput]:
        if not isinstance(items, list):
            raise InvalidRequest("items must be a list of fixture objects")
        if not items:
            raise InvalidRequest("items must contain at least one fixture")
        if len(items) > MAX_FIXTURE_ITEMS:
            raise InvalidRequest(f"items must contain at most {MAX_FIXTURE_ITEMS} fixtures")
        normalized: list[FixtureInput] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, dict) or set(item) != _ITEM_KEYS:
                raise InvalidRequest(
                    "each fixture item must be an object with exactly name and payload"
                )
            name = self._validate_label(
                item["name"], label="fixture name", max_length=MAX_FIXTURE_NAME_LENGTH
            )
            if name in seen:
                raise InvalidRequest(f"duplicate fixture name: {name!r}")
            seen.add(name)
            payload = self._canonical_payload(item["payload"], name=name)
            normalized.append(FixtureInput(name=name, payload=payload))
        normalized.sort(key=lambda fixture: fixture.name)
        return normalized

    # -- commands / queries ----------------------------------------------

    def create_fixture_set(
        self,
        *,
        name: Any,
        source: Any = None,
        items: Any = None,
        generator: Any = None,
        subset: Any = None,
    ) -> FixtureSet:
        set_name = self._validate_label(name, label="name", max_length=100)
        if generator is not None:
            if items is not None:
                raise InvalidRequest("items and generator are mutually exclusive")
            if source is not None:
                raise InvalidRequest("source cannot be combined with generator")
            if generator != GOLDEN_GENERATOR:
                raise InvalidRequest(f"generator must be {GOLDEN_GENERATOR!r}")
            subset_name = "all" if subset is None else subset
            if not isinstance(subset_name, str):
                raise InvalidRequest("subset must be a string")
            fixtures_input = load_golden_fixtures(subset_name)
            if not fixtures_input:
                raise InvalidRequest("golden fixture set is empty")
            if len(fixtures_input) > MAX_FIXTURE_ITEMS:
                raise InvalidRequest(
                    f"items must contain at most {MAX_FIXTURE_ITEMS} fixtures"
                )
            source_value = GOLDEN_SOURCE
        else:
            if subset is not None:
                raise InvalidRequest("subset requires generator='rag_golden_set'")
            if items is None:
                raise InvalidRequest("either items or generator is required")
            fixtures_input = self._normalize_items(items)
            source_value = (
                EXPLICIT_SOURCE
                if source is None
                else self._validate_label(source, label="source", max_length=100)
            )

        set_id = str(uuid.uuid4())
        created_at = self.clock.now()
        fixtures = [
            Fixture(
                id=str(uuid.uuid4()),
                set_id=set_id,
                name=fixture.name,
                payload=copy.deepcopy(fixture.payload),
                payload_hash=fixture_payload_hash(fixture.payload),
            )
            for fixture in fixtures_input
        ]
        fixture_set = FixtureSet(
            id=set_id,
            name=set_name,
            source=source_value,
            item_count=len(fixtures),
            hash=fixture_set_hash(fixtures_input),
            created_at=created_at,
        )
        return self.repo.create_fixture_set(fixture_set, fixtures)

    def get_fixture_set(self, set_id: Any) -> FixtureSet:
        try:
            normalized = str(uuid.UUID(str(set_id)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise FixtureSetNotFound(f"fixture set {set_id} not found") from exc
        fixture_set = self.repo.get_fixture_set(normalized)
        if fixture_set is None:
            raise FixtureSetNotFound(f"fixture set {normalized} not found")
        return fixture_set

    def list_fixture_sets(self) -> list[FixtureSet]:
        return self.repo.list_fixture_sets()

    def list_fixtures(
        self, set_id: Any, *, limit: int | None = None, offset: int = 0
    ) -> tuple[list[Fixture], int, int, int]:
        fixture_set = self.get_fixture_set(set_id)
        effective_limit = self.settings.api_default_page_size if limit is None else limit
        if effective_limit < 1:
            raise InvalidRequest("limit must be >= 1")
        if effective_limit > self.settings.api_max_page_size:
            raise InvalidRequest(f"limit must be <= {self.settings.api_max_page_size}")
        if offset < 0:
            raise InvalidRequest("offset must be >= 0")
        items, total = self.repo.list_fixtures(
            fixture_set.id, limit=effective_limit, offset=offset
        )
        return items, total, effective_limit, offset
