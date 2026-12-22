# Architecture diagrams (supplementary)

These diagrams are **additive** visual companions to the living Mermaid diagrams in
[`README.md`](../../README.md) and [`docs/architecture.md`](../architecture.md). Mermaid remains
the diffable, always-current source; these files are editorial renders that can be restyled or
dropped without touching the technical docs.

| File | Source | Notes |
|---|---|---|
| [`architecture-overview.html`](architecture-overview.html) | editable source (self-contained HTML + inline SVG) | Diagram Design skill, type **Architecture**, `doc-wide` 1280x720, balanced detail |
| [`architecture-overview.svg`](architecture-overview.svg) | exported from the HTML with `export_svg.py` | standalone SVG for docs/README embedding |

## How it was produced

- Tool: [`cathrynlavery/diagram-design`](https://github.com/cathrynlavery/diagram-design)
  (MIT), skill `skills/diagram-design` at commit `70eafe3` (plugin version 2.6.279).
- Skin: shipped default skin (unattended choice; paper `#f5f5f5`, ink `#2d3142`, accent
  `#bf4520`, link `#2e5aa8`). It can be restyled later with a style-guide profile.
- Model: 9 nodes, 11 connectors, 2 zones, 2 focal nodes (API and MCP tool gateway), 1–2 accent
  elements; the legend is a bottom strip. The full system is condensed to one overview; split
  into detail diagrams before adding more nodes to this one.
- Visual review: automated checks plus a local Chromium screenshot via the repository's Node
  Playwright tool. `export_png.py` was not run because Python Playwright is not installed in the
  project venv; the SVG export succeeded.

## Checks and regeneration

Run the bundled checks from an installed/cloned Diagram Design skill directory (Python 3.9+,
stdlib only for these checks and SVG export):

```bash
python <diagram-design>/skills/diagram-design/scripts/self_check.py docs/diagrams/architecture-overview.html
python <diagram-design>/skills/diagram-design/scripts/verify_geometry.py docs/diagrams/architecture-overview.html
python <diagram-design>/skills/diagram-design/scripts/export_svg.py docs/diagrams/architecture-overview.html
```

Last verified locally on 2026-12-23:

- `self_check.py`: `OK`
- `verify_geometry.py`: `0 finding(s)`
- `export_svg.py`: wrote `architecture-overview.svg`

Content check against the code: API control plane, PostgreSQL 16, Redis 7 + RQ (run ids only),
worker runtime roles, Docker sandbox, workspace store (manifest + CAS), MCP tool gateway
(policy/approvals/audit/tool calls), MCP tool servers, and observability (OTel/metrics/JSON
logs) match the M1–M4 implementation; no planned M5/M6 components are shown as built.
