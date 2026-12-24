"""M6-T10 review: threat rows have final statuses/evidence; designs and ADRs are accepted."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ALLOWED_STATUSES = ("mitigated (test)", "mitigated (design)", "accepted (", "out of scope")


def _threat_rows() -> list[list[str]]:
    rows = []
    for line in (ROOT / "docs" / "THREAT_MODEL.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("| TH-"):
            columns = [part.strip() for part in line.strip().strip("|").split("|")]
            assert len(columns) == 7, line
            rows.append(columns)
    return rows


def test_every_threat_has_final_status_evidence_and_accepted_reason():
    rows = _threat_rows()
    assert [row[0] for row in rows] == [f"TH-{number:02d}" for number in range(1, 29)]
    for threat_id, _threat, _zone, _control, evidence, _milestone, status in rows:
        assert status.lower().startswith(ALLOWED_STATUSES), (threat_id, status)
        assert "planned" not in status.lower(), threat_id
        assert len(evidence) > 12 and ("reports/" in evidence or "tests/" in evidence), (
            threat_id,
            evidence,
        )
        if status.lower().startswith("accepted"):
            reason = status.split("(", 1)[1].rstrip(")")
            assert len(reason.strip()) > 3, (threat_id, status)


def test_designs_and_adrs_are_accepted_with_filled_spec_vs_reality():
    for path in sorted((ROOT / "docs" / "adr").glob("*.md")):
        if "template" in path.name:
            continue
        text = path.read_text(encoding="utf-8")
        assert "Status | accepted" in text or "| Status | accepted" in text, path.name
        section = text.split("Spec vs reality", 1)[1]
        assert "Not implemented yet" not in section, path.name
        assert section.strip(), path.name

    for path in sorted((ROOT / "docs" / "design").glob("*.md")):
        if "template" in path.name:
            continue
        text = path.read_text(encoding="utf-8")
        assert "Spec vs reality" in text, path.name
        if path.name.startswith("006-"):
            section = text.split("## 10. Spec vs reality", 1)[1]
            assert "Not implemented yet" not in section, path.name
            table_rows = [
                line
                for line in section.splitlines()
                if line.startswith("| ")
                and not line.startswith("| Spec said")
                and not line.startswith("|---")
            ]
            assert len(table_rows) >= 3, path.name
