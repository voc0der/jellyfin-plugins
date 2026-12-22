#!/usr/bin/env python3
"""Summarise Cobertura coverage reports, and optionally hold each to a line coverage floor.

Usage: coverage.py RESULTS_DIR [--minimum PERCENT] [--title TITLE]

RESULTS_DIR holds one subdirectory per test project, each with the coverage.cobertura.xml
that `dotnet test --collect:"XPlat Code Coverage"` wrote, or coverage.py. The summary goes to stdout and,
under GitHub Actions, to the job summary.

With --minimum, every report must cover at least that share of its lines. The comparison
is made on the integer counts, not coverlet's truncated line-rate or a rounded display
value, so --minimum 100 means every line, not 99.995% of them. Reports are held to the
floor one at a time rather than merged: two test projects covering the same assembly
would otherwise count its lines twice.
"""

import argparse
from decimal import Decimal, InvalidOperation
import os
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


def percent(value):
    try:
        number = Decimal(value)
    except InvalidOperation:
        raise argparse.ArgumentTypeError(f"not a number: {value!r}") from None
    if not 0 <= number <= 100:
        raise argparse.ArgumentTypeError(f"not a percentage: {value}")
    return number


def read(report):
    root = ET.parse(report).getroot()
    counts = {
        key: int(root.attrib[key])
        for key in ("lines-covered", "lines-valid", "branches-covered", "branches-valid")
    }
    if not 0 <= counts["lines-covered"] <= counts["lines-valid"]:
        raise ValueError("lines-covered is outside 0..lines-valid")
    if not 0 <= counts["branches-covered"] <= counts["branches-valid"]:
        raise ValueError("branches-covered is outside 0..branches-valid")
    return counts


def share(covered, total):
    return f"{100 * covered / total:.2f}% ({covered}/{total})" if total else "none"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results", type=Path)
    parser.add_argument("--minimum", type=percent)
    parser.add_argument("--title", default=".NET coverage")
    args = parser.parse_args(argv)

    reports = sorted(args.results.rglob("coverage.cobertura.xml"))
    lines = [f"## {args.title}", ""]
    failures = []

    if not reports:
        lines.append("No coverage reports were written. Does the test project reference coverlet.collector?")
        if args.minimum is not None:
            failures.append(f"no coverage reports in {args.results}, so the {args.minimum}% floor cannot be checked")
    else:
        lines += ["| Tests | Lines | Branches |", "| --- | --- | --- |"]

    for report in reports:
        name = report.relative_to(args.results).parts[0] if report.parent != args.results else report.name
        try:
            counts = read(report)
        except (OSError, ET.ParseError, KeyError, ValueError) as error:
            failures.append(f"{report}: not a usable coverage report: {error}")
            continue

        covered, total = counts["lines-covered"], counts["lines-valid"]
        lines.append(
            f"| {name} | {share(covered, total)} "
            f"| {share(counts['branches-covered'], counts['branches-valid'])} |"
        )

        if args.minimum is not None:
            if total == 0:
                failures.append(f"{name}: the report covers no lines at all")
            elif Decimal(covered) * 100 < args.minimum * total:
                failures.append(f"{name}: line coverage {share(covered, total)} is below the required {args.minimum}%")

    if args.minimum is not None:
        lines += ["", f"Required line coverage: {args.minimum}% per report."]

    summary = "\n".join(lines) + "\n"
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
            output.write(summary)

    for failure in failures:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            print(f"::error::{failure}")
        else:
            print(f"error: {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
