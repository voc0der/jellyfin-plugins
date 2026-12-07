#!/usr/bin/env bash
# Checks that build.sh produced one archive Jellyfin will install as the plugin the
# catalogue describes.
#
# Jellyfin extracts the archive's single top-level folder into its plugins directory and
# reads meta.json from it when the plugin is installed by hand. A meta.json whose name
# differs from the catalogue entry's installs beside the catalogue's copy instead of over
# it, leaving two copies loaded; one with another plugin's GUID is that plugin.
#
# Usage: check-archive.sh VERSION
#   Run from the plugin repository's root, after build.sh.
#   MANIFESTS  The plugin's catalogue files (default: manifest.json); the first one's entry
#              for the archive's GUID is what the archive must agree with.
#
# Prints archive=, name=, guid= and abi= lines, for $GITHUB_OUTPUT.
set -euo pipefail

if [ "$#" -ne 1 ]; then
  echo "usage: $0 VERSION" >&2
  exit 2
fi
version="$1"

fail() {
  if [ "${GITHUB_ACTIONS:-}" = "true" ]; then
    echo "::error::$*"
  else
    echo "error: $*" >&2
  fi
  exit 1
}

read -r -a manifests <<< "$(printf '%s' "${MANIFESTS:-manifest.json}" | tr '\n' ' ')"

shopt -s nullglob
archives=(artifacts/*.zip)
shopt -u nullglob
if [ "${#archives[@]}" -ne 1 ]; then
  fail "build.sh must leave exactly one archive in artifacts/; found ${#archives[@]}: ${archives[*]:-none}."
fi
archive="${archives[0]}"

mapfile -t tops < <(unzip -Z1 "$archive" | cut -d/ -f1 | sort -u)
if [ "${#tops[@]}" -ne 1 ] || ! unzip -Z1 "$archive" | grep -q '/'; then
  fail "$archive must hold a single top-level folder, the one Jellyfin extracts; it holds: ${tops[*]}."
fi
folder="${tops[0]}"

if ! unzip -Z1 "$archive" | grep -qE "^${folder}/[^/]+\.dll$"; then
  fail "$archive has no assembly in ${folder}/."
fi

if ! meta="$(unzip -p "$archive" "${folder}/meta.json" 2>/dev/null)" || ! jq -e 'type == "object"' <<< "$meta" > /dev/null 2>&1; then
  fail "$archive has no valid ${folder}/meta.json."
fi

field() {
  jq -r --arg key "$1" '.[$key] // empty' <<< "$meta"
}

guid="$(field guid | tr '[:upper:]' '[:lower:]')"
name="$(field name)"
meta_version="$(field version)"
abi="$(field targetAbi)"

if [ "$meta_version" != "$version" ]; then
  fail "meta.json says version '${meta_version}', but this build is ${version}."
fi
if ! [[ "$abi" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  fail "meta.json targetAbi '${abi}' is not a four-part version."
fi

entry="$(jq -c --arg guid "$guid" '[.[] | select((.guid // "" | ascii_downcase) == $guid)]' "${manifests[0]}")"
if [ "$(jq length <<< "$entry")" -ne 1 ]; then
  fail "meta.json's GUID '${guid}' does not match exactly one entry in ${manifests[0]}."
fi
catalogue_name="$(jq -r '.[0].name' <<< "$entry")"
if [ "$name" != "$catalogue_name" ]; then
  fail "meta.json names the plugin '${name}', but ${manifests[0]} calls it '${catalogue_name}'; Jellyfin would install the two side by side."
fi

echo "${archive}: ${name} ${version}, GUID ${guid}, targetAbi ${abi}" >&2
unzip -l "$archive" >&2

echo "archive=${archive}"
echo "name=$(basename "$archive" .zip)"
echo "guid=${guid}"
echo "abi=${abi}"
