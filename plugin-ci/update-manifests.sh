#!/usr/bin/env bash
# Adds a published release to the plugin's catalogue files.
#
# The checksum and the targetAbi come from the archive as the release serves it, not from
# the local build output: the catalogue's checksum then describes the exact bytes behind
# the URL it publishes, and its ABI cannot disagree with what the plugin declares.
#
# Usage: update-manifests.sh ARCHIVE VERSION TAG CHANGELOG
#   ARCHIVE    The archive downloaded back from the release.
#   MANIFESTS  The plugin's catalogue files (default: manifest.json). The entry for the
#              archive's GUID gets the new version in each. The first file is the source
#              of the plugin's description; later ones are brought in line with it, since
#              two catalogues describing one plugin differently is a bug waiting for
#              somebody to edit one of them.
#   GITHUB_REPOSITORY  owner/repo the release lives in.
set -euo pipefail

if [ "$#" -ne 4 ]; then
  echo "usage: $0 ARCHIVE VERSION TAG CHANGELOG" >&2
  exit 2
fi
archive="$1" version="$2" tag="$3" changelog="$4"
repository="${GITHUB_REPOSITORY:?GITHUB_REPOSITORY must name the release repository}"

fail() {
  if [ "${GITHUB_ACTIONS:-}" = "true" ]; then
    echo "::error::$*"
  else
    echo "error: $*" >&2
  fi
  exit 1
}

read -r -a manifests <<< "$(printf '%s' "${MANIFESTS:-manifest.json}" | tr '\n' ' ')"

meta="$(unzip -p "$archive" '*/meta.json')"
guid="$(jq -r '.guid | ascii_downcase' <<< "$meta")"
abi="$(jq -r '.targetAbi' <<< "$meta")"
checksum="$(md5sum "$archive" | awk '{print $1}')"
timestamp="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"
url="https://github.com/${repository}/releases/download/${tag}/$(basename "$archive")"

image_url=""
if [ -f icon.png ]; then
  image_url="https://raw.githubusercontent.com/${repository}/main/icon.png"
fi

primary="${manifests[0]}"
description="$(jq -c --arg guid "$guid" \
  'first(.[] | select((.guid // "" | ascii_downcase) == $guid))
   | {guid, name, overview, description, category, owner} | with_entries(select(.value != null))' \
  "$primary")"

for manifest in "${manifests[@]}"; do
  if jq -e --arg guid "$guid" --arg version "$version" \
      'any(.[]; (.guid // "" | ascii_downcase) == $guid and any(.versions[]?; .version == $version))' \
      "$manifest" > /dev/null; then
    fail "${manifest} already lists version ${version}."
  fi

  if [ "$manifest" = "$primary" ]; then
    shared='{}'
  else
    shared="$description"
  fi

  jq --arg guid "$guid" \
     --argjson shared "$shared" \
     --arg version "$version" \
     --rawfile changelog "$changelog" \
     --arg abi "$abi" \
     --arg url "$url" \
     --arg checksum "$checksum" \
     --arg timestamp "$timestamp" \
     --arg imageUrl "$image_url" \
     'map(
        if (.guid // "" | ascii_downcase) == $guid then
          . + $shared
          | (if $imageUrl == "" then del(.imageUrl) else .imageUrl = $imageUrl end)
          | .versions = [{
              "version": $version,
              "changelog": $changelog,
              "targetAbi": $abi,
              "sourceUrl": $url,
              "checksum": $checksum,
              "timestamp": $timestamp
            }] + (.versions // [])
        else . end
      )' "$manifest" > "${manifest}.tmp"

  # The catalogue is what servers read. Assert what it now leads with rather than assume
  # the filter above did what it reads like.
  if ! jq -e --arg guid "$guid" --arg version "$version" --arg abi "$abi" --arg checksum "$checksum" '
      [.[] | select((.guid // "" | ascii_downcase) == $guid)] as $entries
      | ($entries | length) == 1
        and $entries[0].versions[0].version == $version
        and $entries[0].versions[0].targetAbi == $abi
        and $entries[0].versions[0].checksum == $checksum' "${manifest}.tmp" > /dev/null; then
    rm -f "${manifest}.tmp"
    fail "${manifest} did not come out leading with ${version} (targetAbi ${abi}) for ${guid}."
  fi

  mv "${manifest}.tmp" "$manifest"
  echo "${manifest}: ${version}, targetAbi ${abi}, md5 ${checksum}, ${url}"
done
