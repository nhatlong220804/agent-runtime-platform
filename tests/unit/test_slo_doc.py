"""M6-T07 unit tests: the SLO table is measured or explicitly unmeasured, with report links."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SLO = ROOT / "docs" / "SLO.md"
LINK_RE = re.compile(r"\]\(\.\./reports/([^)#]+\.md)\)")


def _rows() -> dict[str, list[str]]:
    rows: dict[str, list[str]] = {}
    for line in SLO.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| S-"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        assert len(cells) == 7, f"expected 7 columns: {line[:80]}"
        rows[cells[0]] = cells
    return rows


def test_slo_has_all_ten_signals_with_targets_and_measured_cells():
    rows = _rows()
    assert list(rows) == [f"S-{index:02d}" for index in range(1, 11)]
    for signal, cells in rows.items():
        target = cells[3]
        measured = cells[4]
        assert target and target.lower() != "unmeasured", f"{signal}: target missing"
        assert "unmeasured" not in target.lower(), f"{signal}: target was rewritten"
        assert measured, f"{signal}: measured cell empty"
        assert measured.lower().startswith("measured"), (
            f"{signal}: measured cell must start with measured or measured (…): {measured[:40]}"
        )
        # Every measured cell links to at least one existing report.
        links = LINK_RE.findall(measured)
        assert links, f"{signal}: measured cell has no report link"
        for link in links:
            assert (SLO.parent / ".." / "reports" / link).resolve().exists(), (
                f"{signal}: missing report {link}"
            )


def test_slo_status_and_unmeasured_gaps_are_explicit():
    text = SLO.read_text(encoding="utf-8")
    assert "Status:** complete (M6-T07)" in text
    assert "unmeasured" in text.lower()
    # Every row that has an unmeasured gap states the gap in the measured cell.
    rows = _rows()
    assert any("unmeasured" in cells[4].lower() for cells in rows.values())
    # A known miss stays recorded as missed, not quietly dropped.
    assert "469.31/695.40" in rows["S-03"][4]
    assert "missed target" in rows["S-03"][4].lower()
    # No placeholder wording left in the SLO table.
    for cells in rows.values():
        assert not re.fullmatch(r"unmeasured", cells[4], re.IGNORECASE), cells[0]
        assert "TBD" not in cells[4] and "TODO" not in cells[4]
