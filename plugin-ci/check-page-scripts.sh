#!/usr/bin/env bash
# Checks that the JavaScript a plugin serves to the browser parses.
#
# Config pages and the scripts beside them are served straight from the DLL with no build
# step, so a syntax error otherwise only shows up in a browser, as a page that never
# loads. Nothing else in CI runs them.
#
# Usage: check-page-scripts.sh FILE...
#   .js .mjs .cjs  Checked as a classic script, then as an ES module; either one passing is
#                  enough, since the page decides which it loads it as.
#   .html          Every inline <script> without a src is extracted and checked the same
#                  way; type="module" ones only as a module.
set -euo pipefail

if [ "$#" -eq 0 ]; then
  echo "usage: $0 FILE..." >&2
  exit 2
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

failures=0

report() {
  failures=$((failures + 1))
  if [ "${GITHUB_ACTIONS:-}" = "true" ]; then
    echo "::error file=$1::$2"
  else
    echo "$1: $2" >&2
  fi
}

# check LABEL SOURCE KIND, where KIND is any or module.
check() {
  local label="$1" source="$2" kind="$3" script_error module_error
  if [ "$kind" = any ] && script_error="$(node --check "$source" 2>&1)"; then
    echo "ok  $label"
    return
  fi
  if module_error="$(node --input-type=module --check < "$source" 2>&1)"; then
    echo "ok  $label (module)"
    return
  fi
  report "$label" "does not parse"
  if [ "$kind" = any ]; then
    printf 'As a script:\n%s\n' "$script_error" >&2
  fi
  printf 'As a module:\n%s\n' "$module_error" >&2
}

for file in "$@"; do
  if [ ! -f "$file" ]; then
    report "$file" "is listed in page-scripts but does not exist"
    continue
  fi

  case "$file" in
    *.js | *.mjs | *.cjs)
      check "$file" "$file" any
      ;;
    *.html | *.htm)
      dir="$work/$(printf '%s' "$file" | tr '/' '_')"
      mkdir -p "$dir"
      python3 - "$file" "$dir" <<'PY'
import html.parser, pathlib, sys

source, out = sys.argv[1], pathlib.Path(sys.argv[2])

class Scripts(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.current = None
        self.count = 0

    def handle_starttag(self, tag, attrs):
        if tag != "script":
            return
        attrs = dict(attrs)
        kind = (attrs.get("type") or "text/javascript").lower()
        if attrs.get("src") or kind not in ("text/javascript", "application/javascript", "module"):
            return
        self.current = ("module" if kind == "module" else "any", [], self.getpos()[0])

    def handle_data(self, data):
        if self.current:
            self.current[1].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.current:
            kind, parts, line = self.current
            self.count += 1
            # Blank lines keep node's line numbers in step with the page's.
            (out / f"{self.count:03d}-line{line}.{kind}.js").write_text("\n" * (line - 1) + "".join(parts))
            self.current = None

parser = Scripts()
parser.feed(pathlib.Path(source).read_text(encoding="utf-8"))
parser.close()
PY
      found=0
      for script in "$dir"/*.js; do
        [ -e "$script" ] || continue
        found=$((found + 1))
        name="$(basename "$script" .js)"
        line="${name#*-line}"
        line="${line%%.*}"
        check "$file (script at line $line)" "$script" "${name##*.}"
      done
      if [ "$found" -eq 0 ]; then
        report "$file" "has no inline script to check; drop it from page-scripts"
      fi
      ;;
    *)
      report "$file" "is neither JavaScript nor HTML"
      ;;
  esac
done

exit $((failures > 0))
