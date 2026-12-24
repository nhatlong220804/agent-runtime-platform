# Accessibility checklist (M5-T11)

Manual and automated review of the read-only console on 2026-12-24. Scope:
`/runs`, `/runs/:runId`, `/diffs`, `/diffs/:diffId`, plus loading, empty, error and
partial-failure states in light and dark colour schemes.

## Automated evidence

```bash
cd console
npm run lint
npm run typecheck
npm test
npm run build
npm run e2e
```

- `e2e/accessibility.spec.ts` uses `@axe-core/playwright` with tags
  `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`.
- Axe scans: `/runs` (populated table), `/runs/e2e-run-detail` (summary,
  timeline, tool calls), `/diffs` (versions, picker form, recent diffs),
  `/diffs/diff-e2e-detail` (provenance, summary, regressions/exclusions, item
  table), `/runs/missing-run` (error alert), `/runs/e2e-run-partial` (partial
  timeline error), `/diffs/diff-e2e-failed` (failed diff alert), and dark-scheme
  `/runs` + `/diffs/diff-e2e-detail`.
- Result: **0 axe violations** on all scanned routes/states/schemes.
- Keyboard tests: full Tab order through skip link → header nav → filters and
  diff create form; keyboard filter apply/reset; pagination activation; opening
  and closing the case explanation; retrying a failed timeline via Enter.
- Status cue test: every rendered `.status-badge` has non-empty label text and
  a non-empty `aria-hidden` glyph, covering all seven run statuses.

## Manual checklist

| Check | Result | Notes |
|---|---|---|
| Every input/select has a programmatic label | pass | `Status`, `Agent`, `Trigger`, `Agent name`, `Base version`, `Candidate version`, `Fixture set`, `Concurrency`, `Flag filter` are bound with `htmlFor`/`id`. |
| Buttons and links have discernible names | pass | Visible text or `aria-label` (`Back to runs`, `Back to diffs`, `Explain <fixture>`); icon glyphs are `aria-hidden`. |
| Page structure and landmarks | pass | Header/nav/main/footer landmarks; one `h1` per page, sections named by `h2`; skip link jumps to `#main-content` (`main` has `tabIndex=-1`). |
| Focus order follows visual order | pass | Skip link is the first tab stop, then primary nav; no positive `tabindex`; form fields tab left-to-right/top-to-bottom; tables put actions in the last column. |
| Visible focus indicator | pass | `:focus-visible` uses a 3 px `--focus` outline with 2 px offset in both schemes; skip link becomes visible on focus. |
| Keyboard-only operation | pass | Filters, Apply/Reset, pagination, version/fixture selects, Create diff, flag filter, Explain/Close, Retry buttons and links are native controls operable with Tab/Enter/Arrow keys. |
| Contrast (light and dark) | pass | Axe colour-contrast rule passes on all scanned routes/states in both schemes; tokens keep text, muted text and links distinct from surface/background. |
| Status not conveyed by colour alone | pass | Status badges show a text label plus a distinct glyph and `data-status` attribute; run timeline shows explicit `from → to` text; errors show code and message text. |
| Error messages associated with context | pass | Error panels use `role="alert"` and are placed inside the affected section (timeline/tool calls/items) so partial failures keep other content available. |
| Tables | pass | Tables have captions (`Runs`, `Recent diffs`, `Tool calls`, `Diff items`) and column headers with `scope="col"`; wide tables scroll inside `.table-wrap`. |
| Untrusted text | pass | Hostile agent names render as text only (Playwright XSS test); no `dangerouslySetInnerHTML`. |

## Known limitations / follow-ups

- No screen-reader manual session was performed; evidence is automated axe plus
  keyboard Playwright runs and the manual checklist above.
- Browser 200% zoom / 320 px reflow was not measured in this milestone; the
  layout uses rem-based spacing, wrapping headers and horizontally scrollable
  tables, but a dedicated zoom pass should be added with the M6 review.
- Applying `/runs` filters remounts the keyed filter form, so focus returns to
  the first filter control rather than staying on `Apply filters`; there is no
  keyboard trap and tabbing forward reaches the results.
- No critical or serious accessibility issues were found.
