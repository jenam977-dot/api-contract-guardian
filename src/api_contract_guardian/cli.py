"""api-guardian CLI: compare two OpenAPI specs, report breaking changes."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .diff import BREAKING, WARNING, diff_specs
from .loader import SpecError, load_spec
from .render import to_html, to_json, to_markdown, to_table

_FORMATS = {"table": to_table, "json": to_json, "markdown": to_markdown,
            "html": to_html}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="api-guardian",
        description="Compare two OpenAPI specs and catch breaking changes "
                    "before your clients do.")
    p.add_argument("old", help="baseline spec (JSON or YAML)")
    p.add_argument("new", help="candidate spec (JSON or YAML)")
    p.add_argument("--format", choices=sorted(_FORMATS), default="table",
                   help="output format (default: table)")
    p.add_argument("--output", "-o", help="write report to this file")
    p.add_argument("--fail-on", choices=["breaking", "warning", "never"],
                   default="breaking",
                   help="exit 1 at this severity or above (default: breaking)")
    p.add_argument("--ignore", action="append", default=[], metavar="CODE",
                   help="ignore a rule code, e.g. --ignore AG011 (repeatable, "
                        "comma-separated allowed)")
    p.add_argument("--ignore-path", action="append", default=[], metavar="TEXT",
                   help="ignore findings whose location contains TEXT (repeatable)")
    p.add_argument("--version", action="version",
                   version=f"api-guardian {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        old, new = load_spec(args.old), load_spec(args.new)
    except SpecError as e:
        print(f"api-guardian: error: {e}", file=sys.stderr)
        return 2
    report = diff_specs(old, new)
    ignored = {c.strip().upper() for group in args.ignore
               for c in group.split(",") if c.strip()}
    if ignored or args.ignore_path:
        report.findings = [
            f for f in report.findings
            if f.code not in ignored
            and not any(t in f.location for t in args.ignore_path)
        ]
    text = _FORMATS[args.format](report)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
        print(f"Report written to {args.output} — verdict {report.verdict}, "
              f"risk {report.risk_score}/100")
    else:
        print(text)
    counts = report.counts()
    if args.fail_on == "breaking" and counts[BREAKING]:
        return 1
    if args.fail_on == "warning" and (counts[BREAKING] or counts[WARNING]):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
