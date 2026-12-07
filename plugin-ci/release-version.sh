#!/usr/bin/env bash
# Works out the next release's version and writes its changelog to CHANGELOG.md.
#
# Releases are numbered MAJOR.MINOR.BUILD.REVISION and each one bumps the revision of
# whichever is newer: the latest release tag reachable from HEAD, or the floor, the
# <Version> in Directory.Build.props or the root project file. Raising the floor there
# starts a new release line. Only tags reachable from HEAD count, so a tag on some other
# branch cannot move main's numbering.
#
# Release tags are the bare version, without a v: the catalogue's version field never had
# one, and a prefix would let a fork's upstream tags (9p4's v4.0.0.x in the SSO plugin)
# pass for this plugin's releases. Tags that do not look like a version are ignored.
#
# Run from the plugin repository's root, with its full history and tags.
#
#   FIRST_RELEASE_BASE  Commit the first release's changelog starts after, when the history
#                       before it is not this plugin's, or the last release was tagged
#                       some other way (default: the whole history).
#   CHANGELOG           Where to write the changelog (default: CHANGELOG.md). CI writes it
#                       outside the checkout, which must stay clean for the manifest push.
#
# Prints version=, tag= and previous= lines, for $GITHUB_OUTPUT.
set -euo pipefail

repository="${GITHUB_REPOSITORY:-}"
changelog="${CHANGELOG:-CHANGELOG.md}"

floor="$(grep -hoP '(?<=<Version>)[0-9]+(\.[0-9]+){3}(?=</Version>)' Directory.Build.props ./*.csproj 2>/dev/null | head -1 || true)"
floor="${floor:-1.0.0.0}"

latest="$(git tag --list '[0-9]*.[0-9]*.[0-9]*.[0-9]*' --merged HEAD --sort=-version:refname \
  | grep -E '^[0-9]+(\.[0-9]+){3}$' | head -n1 || true)"

base="$(printf '%s\n' "$floor" ${latest:+"$latest"} | sort -V | tail -n1)"
IFS=. read -r major minor build revision <<< "$base"
version="${major}.${minor}.${build}.$((revision + 1))"
tag="${version}"

# A tag that exists but is not reachable from HEAD would make gh release create attach
# this build to someone else's commit, or fail after the catalogue moved. Stop first.
if git rev-parse -q --verify "refs/tags/${tag}" > /dev/null; then
  echo "Tag ${tag} already exists but is not reachable from HEAD; refusing to reuse it." >&2
  exit 1
fi

previous="${latest:-${FIRST_RELEASE_BASE:-}}"

echo "Floor ${floor}, latest release ${latest:-none}, new version ${version}." >&2

{
  echo "## What's Changed"
  echo ""
  if [ -n "$previous" ]; then
    git log "${previous}..HEAD" --pretty=format:'- %s (%h)' --no-merges
  else
    git log --pretty=format:'- %s (%h)' --no-merges
  fi
  echo ""
  if [ -n "$previous" ] && [ -n "$repository" ]; then
    echo ""
    echo "**Full Changelog**: https://github.com/${repository}/compare/${previous}...${tag}"
  fi
} > "$changelog"

echo "version=${version}"
echo "tag=${tag}"
echo "previous=${previous}"
