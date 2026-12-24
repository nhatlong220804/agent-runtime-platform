"""Build a markdown summary for the nightly heavy CI run from downloaded artifacts."""

from __future__ import annotations

import argparse
from pathlib import Path


def render_summary(
    artifacts_dir: Path, *, run_url: str, commit: str, ref: str
) -> str:
    files = sorted(path for path in artifacts_dir.rglob("*") if path.is_file())
    lines = [
        "# Nightly heavy harness summary",
        "",
        f"- Ref: `{ref}`",
        f"- Commit: `{commit}`",
        f"- Run: {run_url}",
        f"- Artifact files: {len(files)}",
        "",
        "Heavy jobs (workspace benchmark, load test, chaos, Playwright e2e) are informational;",
        "regressions are compared against the same-run baseline or reviewed manually (ADR 010).",
        "",
        "| Artifact file | Bytes |",
        "|---|---|",
    ]
    for path in files:
        relative = path.relative_to(artifacts_dir).as_posix()
        lines.append(f"| `{relative}` | {path.stat().st_size} |")
    if not files:
        lines.append("| (no artifact files) | 0 |")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts-dir", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--run-url", default="")
    parser.add_argument("--commit", default="")
    parser.add_argument("--ref", default="")
    args = parser.parse_args(argv)
    text = render_summary(
        Path(args.artifacts_dir),
        run_url=args.run_url,
        commit=args.commit,
        ref=args.ref,
    )
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
