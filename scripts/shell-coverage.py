#!/usr/bin/env python3
"""Measure which lines of the shell scripts a command runs, tests usually.

Usage: shell-coverage.py RESULTS_DIR SCRIPT... -- COMMAND [ARG...]

Runs COMMAND with every bash script it starts traced, however deep, and writes
RESULTS_DIR/coverage.cobertura.xml for the SCRIPTs, which plugin-ci/coverage.py can hold to a
floor. Runs into the same RESULTS_DIR add up, so two test suites can share a report. Exits
with COMMAND's status.

What ran comes from bash itself: BASH_ENV turns xtrace on in every script, writing to a file
of its own so stdout and stderr stay as the tests expect them. What could have run comes from
bash's grammar. A line counts when a statement starts on it, and is covered when any statement
starting on it ran. A statement counts once however many lines it spans, so the jq, awk or
Python program inside one, or a command substituted into it, is part of it, not lines of shell
of its own.
"""

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

import tree_sitter
import tree_sitter_bash

# Read by every bash as it starts. A trace file per process keeps scripts that run at the same
# time out of each other's lines. A script started through a symlink says where it really is,
# since the link may be gone by the time the traces are read.
TRACER = r"""exec {BASH_XTRACEFD}>>"$SHELL_COVERAGE_TRACES/$$"
if [ -L "$0" ]; then
  printf '\x1e%s\x1f%s\x1e\n' "$0" "$(realpath "$0")" >&"$BASH_XTRACEFD"
fi
PS4=$'+\x1f${BASH_SOURCE[0]-}\x1f${LINENO}\x1f'
set -x
"""
LINK = re.compile(r"\x1e([^\x1f]+)\x1f([^\x1e]+)\x1e")
TRACED = re.compile(r"\x1f([^\x1f\n]+)\x1f(\d+)\x1f")

# Statements bash traces as one.
SIMPLE = {"command", "declaration_command", "unset_command", "test_command",
          "variable_assignment", "variable_assignments"}
# Statements bash traces the first line of, besides the statements inside them.
HEADED = {"for_statement", "c_style_for_statement", "case_statement"}
SUBSTITUTED = {"command_substitution", "process_substitution"}


def statements(node):
    """Yield the first and last line of every statement under a syntax node."""
    first, last = node.start_point[0] + 1, node.end_point[0] + 1
    if node.type in SIMPLE:
        yield first, last
    elif node.type not in SUBSTITUTED:
        if node.type in HEADED:
            yield first, first
        for child in node.named_children:
            yield from statements(child)


def measure(script, ran):
    """Return {line: covered} for a script, given the lines bash says ran."""
    parser = tree_sitter.Parser(tree_sitter.Language(tree_sitter_bash.language()))
    root = parser.parse(script.read_bytes()).root_node
    if root.has_error:
        raise ValueError(f"{script} does not parse as bash, so its coverage cannot be measured")
    lines = {}
    for first, last in statements(root):
        # bash may report a statement that spans lines at any one of them.
        lines[first] = lines.get(first, False) or not ran.isdisjoint(range(first, last + 1))
    return lines


def read(traces):
    """Return {script: lines that ran} from every trace file."""
    ran = {}
    for trace in traces.iterdir():
        text = trace.read_text(encoding="utf-8", errors="replace")
        links = dict(LINK.findall(text))
        for source, line in set(TRACED.findall(text)):
            ran.setdefault(Path(links.get(source, source)).resolve(), set()).add(int(line))
    return ran


def write(report, scripts):
    total = sum(len(lines) for lines in scripts.values())
    covered = sum(sum(lines.values()) for lines in scripts.values())
    root = ET.Element("coverage", {
        "lines-covered": str(covered), "lines-valid": str(total),
        "branches-covered": "0", "branches-valid": "0",
    })
    classes = ET.SubElement(ET.SubElement(ET.SubElement(root, "packages"), "package", name="shell"), "classes")
    for script, lines in scripts.items():
        element = ET.SubElement(classes, "class", name=script.name, filename=str(script))
        element = ET.SubElement(element, "lines")
        for number, hit in sorted(lines.items()):
            ET.SubElement(element, "line", number=str(number), hits=str(int(hit)))
    ET.ElementTree(root).write(report, encoding="utf-8", xml_declaration=True)


def main():
    arguments, separator, command = sys.argv[1:], "--", []
    if separator in arguments:
        split = arguments.index(separator)
        arguments, command = arguments[:split], arguments[split + 1:]
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0], usage="%(prog)s RESULTS_DIR SCRIPT... -- COMMAND [ARG...]")
    parser.add_argument("results", type=Path)
    parser.add_argument("scripts", type=Path, nargs="+")
    args = parser.parse_args(arguments)
    if not command:
        parser.error("no COMMAND to run after --")

    results = args.results.resolve()
    traces = results / "traces"
    traces.mkdir(parents=True, exist_ok=True)
    tracer = results / "tracer.sh"
    tracer.write_text(TRACER, encoding="utf-8")
    status = subprocess.run(
        command, env={**os.environ, "BASH_ENV": str(tracer), "SHELL_COVERAGE_TRACES": str(traces)}).returncode

    ran = read(traces)
    scripts = {script: measure(script, ran.get(script.resolve(), set())) for script in args.scripts}
    write(results / "coverage.cobertura.xml", scripts)
    for script, lines in scripts.items():
        missed = [str(number) for number, hit in sorted(lines.items()) if not hit]
        print(f"{script}: {len(lines) - len(missed)}/{len(lines)} lines"
              + (f", not {', '.join(missed)}" if missed else ""))
    return status


if __name__ == "__main__":
    sys.exit(main())
