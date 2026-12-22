"""Tests for scripts/shell-coverage.py. They need the packages in scripts/requirements.txt.

    python3 -m unittest discover -s scripts/tests
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "shell-coverage.py"

try:
    import tree_sitter_bash
except ImportError:
    tree_sitter_bash = None


@unittest.skipUnless(tree_sitter_bash, "the packages in scripts/requirements.txt are not installed")
class ShellCoverage(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def script(self, name, text):
        path = self.root / name
        path.write_text("#!/usr/bin/env bash\n" + textwrap.dedent(text))
        path.chmod(0o755)
        return path

    def measure(self, *scripts, command):
        return subprocess.run([sys.executable, str(SCRIPT), "results", *map(str, scripts), "--", *map(str, command)],
                              cwd=self.root, capture_output=True, text=True)

    def lines(self, name):
        """Returns the lines of a script that ran, and the ones that did not."""
        report = ET.parse(self.root / "results" / "coverage.cobertura.xml")
        lines = report.find(f".//class[@name='{name}']/lines")
        ran = {hits: [int(line.get("number")) for line in lines if line.get("hits") == hits] for hits in "10"}
        return ran["1"], ran["0"]

    def test_lines_that_ran_and_lines_that_did_not(self):
        script = self.script("a.sh", """\
            if [ "$1" = yes ]; then
              echo yes
            else
              echo no
            fi

            # A comment.
            unused() {
              echo unused
            }
            """)
        result = self.measure(script, command=[script, "yes"])
        self.assertEqual(self.lines("a.sh"), ([2, 3], [5, 10]))
        self.assertIn(f"{script}: 2/4 lines, not 5, 10", result.stdout)

    def test_a_statement_counts_once_however_many_lines_it_spans(self):
        script = self.script("a.sh", """\
            names=(
              one
              # a comment between them
              two
            )
            awk 'BEGIN {
              if (0)
                print "never"
            }'
            found=$(printf '%s\\n' "${names[@]}" \\
              | grep one)
            cat <<'TEXT'
            [ -f not-a-command ]
            TEXT
            echo \\
              "$found"
            """)
        self.measure(script, command=[script])
        self.assertEqual(self.lines("a.sh"), ([2, 7, 11, 13, 16], []))

    def test_loops_cases_and_lists(self):
        script = self.script("a.sh", """\
            for word in "$@"; do
              case "$word" in
                one) echo 1 ;;
                two)
                  echo 2
                  ;;
              esac
            done
            for ((i = 0; i < 1; i++)); do :; done
            while read -r line; do
              echo "$line"
            done < <(printf 'text\\n')
            [ -z "$1" ] ||
              echo given
            [ -n "$1" ] ||
              { echo missing; exit 1; }
            """)
        self.measure(script, command=[script, "one"])
        self.assertEqual(self.lines("a.sh"), ([2, 3, 4, 10, 11, 12, 14, 15, 16], [6, 17]))

    def test_a_script_run_by_another_through_a_link_is_measured(self):
        inner = self.script("inner.sh", "echo inner\n")
        (self.root / "links").mkdir()
        outer = self.script("outer.sh", """\
            ln -s "$1" links/inner.sh
            links/inner.sh
            rm links/inner.sh
            """)
        self.measure(inner, outer, command=[outer, inner])
        self.assertEqual(self.lines("inner.sh"), ([2], []))
        self.assertEqual(self.lines("outer.sh"), ([2, 3, 4], []))

    def test_runs_into_one_directory_add_up(self):
        script = self.script("a.sh", """\
            [ "$1" = a ] && \\
              echo a
            [ "$1" = b ] && \\
              echo b
            """)
        self.measure(script, command=[script, "a"])
        self.assertEqual(self.lines("a.sh"), ([2, 3, 4], [5]))
        self.measure(script, command=[script, "b"])
        self.assertEqual(self.lines("a.sh"), ([2, 3, 4, 5], []))

    def test_a_script_nothing_runs_counts_against_the_total(self):
        used, unused = self.script("used.sh", "echo used\n"), self.script("unused.sh", "echo a\necho b\n")
        self.measure(used, unused, command=[used])
        self.assertEqual(self.lines("unused.sh"), ([], [2, 3]))
        report = ET.parse(self.root / "results" / "coverage.cobertura.xml").getroot()
        self.assertEqual((report.get("lines-covered"), report.get("lines-valid")), ("1", "3"))

    def test_the_command_behaves_as_it_does_unmeasured(self):
        script = self.script("a.sh", "echo out\necho err >&2\nexit 3\n")
        result = self.measure(script, command=[script])
        self.assertEqual(result.returncode, 3)
        self.assertTrue(result.stdout.startswith("out\n"))
        self.assertEqual(result.stderr, "err\n")

    def test_a_script_that_does_not_parse_cannot_be_measured(self):
        script = self.script("a.sh", "if true; then\n")
        result = self.measure(script, command=["true"])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not parse as bash", result.stderr)

    def test_a_command_is_required(self):
        script = self.script("a.sh", "echo\n")
        self.assertIn("no COMMAND to run", self.measure(script, command=[]).stderr)
        result = subprocess.run([sys.executable, str(SCRIPT), "results", str(script)],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)


if __name__ == "__main__":
    unittest.main()
