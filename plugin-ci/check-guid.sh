#!/usr/bin/env bash
# Checks that a plugin has one identity everywhere it is written down, and that no other
# plugin already uses it.
#
# A plugin's GUID is its identity to Jellyfin. Two plugins sharing one make Jellyfin's
# behaviour undefined, and the catalogue refuses to build while they do, so a collision
# released by one plugin stalls the catalogue for all of them. A GUID that drifts between
# Plugin.cs and the config page loads fine and only breaks the page, with a 404 and a
# spinner that never resolves. Both have happened in this family.
#
# Run from the plugin repository's root.
#
#   GUID_FILES  Files that must each name the plugin GUID, and no other, such as Plugin.cs
#               and the config page. Space- or newline-separated. Directory.Build.props
#               joins them on its own when it declares <PluginGuid>.
#   MANIFESTS   The plugin's catalogue files (default: manifest.json). Each must hold
#               exactly one entry for the GUID.
#   REPOSITORY  owner/repo of this plugin (default: $GITHUB_REPOSITORY, else origin's).
#
#   --remote    Also refuse a GUID that another plugin publishes in a known catalogue.
set -euo pipefail

guid_re='[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}'

# GUIDs that belong to someone, as "guid owner/repo name". An entry naming this repository
# is this plugin and is skipped; the catalogues below cover the rest when --remote is on,
# so this list is what still holds when they cannot be reached.
known_taken=(
  "eb5d7894-8eef-4b36-aa6f-5d124e828ce1 jellyfin/jellyfin-plugin-template Jellyfin plugin template"
  "c3d840e2-b80d-4f3f-93c7-8b246d01ce0f voc0der/jellyfin-plugin-arr-calendar Arr Calendar"
  "f5a3c7e1-9b2d-4f6a-8e0c-1d3b5a7c9e2f voc0der/jellyfin-plugin-imdb-ratings IMDb Ratings"
  "6b416775-6a90-436f-a034-796c52f5a317 voc0der/jellyfin-plugin-restore-userdata-after-move Restore User Data After Move"
  "c937e280-0ac7-4250-a620-8c5892e628fe voc0der/jellyfin-plugin-seerr-integration Seerr Integration"
  "1ac3cf0f-f0f9-443a-be08-be38e48ff683 voc0der/jellyfin-plugin-seerr-proxy Seerr Proxy"
  "8d4bcbe8-ddd2-4c3a-ba8f-a7b500943e6b voc0der/jellyfin-plugin-session-provisioning Session Provisioning"
  "3c3b1a1d-7470-466f-a565-b3041e54724d voc0der/jellyfin-plugin-sso SSO Authentication"
  "9f276cce-98c3-4554-b495-61cf673cf34c voc0der/jellyfin-plugin-torrent-throttle Torrent Throttle"
  "2ce6b237-2610-4dfd-a34b-3f4c2ac64a88 voc0der/jellyfin-plugin-transcode-guard Transcode Guard"
  "cc042ae4-6079-43ed-ba0c-5a6a4ac3306d voc0der/jellyfin-plugin-ytdl-material ytdl-material"
  "fdcf27a6-bd64-42e3-9f57-41880552bf83 -/- Transcode Nag"
  "a1b2c3d4-e5f6-4a5b-8c9d-0e1f2a3b4c5d K3ntas/jellyfin-plugin-ratings K3ntas Ratings"
  # The SSO plugin continues 9p4's under its own GUID: sharing 9p4's would make Jellyfin
  # update a 9p4 installation into this plugin.
  "505ce9d1-d916-42fa-86ca-673ef241d7df 9p4/jellyfin-plugin-sso SSO Authentication (9p4)"
)

remote_manifests=(
  "https://repo.jellyfin.org/files/plugin/manifest.json"
  "https://raw.githubusercontent.com/voc0der/jellyfin-plugins/main/manifest.json"
  "https://raw.githubusercontent.com/n00bcodr/jellyfin-plugins/main/manifest.json"
  "https://raw.githubusercontent.com/K3ntas/jellyfin-plugin-ratings/main/manifest.json"
  "https://raw.githubusercontent.com/9p4/jellyfin-plugin-sso/manifest-release/manifest.json"
)

errors=0

error() {
  errors=$((errors + 1))
  if [ "${GITHUB_ACTIONS:-}" = "true" ]; then
    echo "::error::$*"
  else
    echo "error: $*" >&2
  fi
}

warning() {
  if [ "${GITHUB_ACTIONS:-}" = "true" ]; then
    echo "::warning::$*"
  else
    echo "warning: $*" >&2
  fi
}

lower() {
  tr '[:upper:]' '[:lower:]'
}

remote=false
for arg in "$@"; do
  case "$arg" in
    --remote) remote=true ;;
    *) echo "usage: $0 [--remote]" >&2; exit 2 ;;
  esac
done

repository="${REPOSITORY:-${GITHUB_REPOSITORY:-}}"
if [ -z "$repository" ]; then
  repository="$(git remote get-url origin 2>/dev/null \
    | sed -nE 's#^(https://github\.com/|git@github\.com:)([^/]+/[^/]+)$#\2#p' | sed 's/\.git$//')" || true
fi
if [ -z "$repository" ]; then
  echo "Cannot tell which repository this is; set REPOSITORY=owner/repo." >&2
  exit 2
fi
repository_lower="$(printf '%s' "$repository" | lower)"

read -r -a manifests <<< "$(printf '%s' "${MANIFESTS:-manifest.json}" | tr '\n' ' ')"
read -r -a guid_files <<< "$(printf '%s' "${GUID_FILES:-}" | tr '\n' ' ')"

# --- Where the GUID is written down ---------------------------------------------------

declare -A found_in=()

if [ -f Directory.Build.props ] && grep -q '<PluginGuid>' Directory.Build.props; then
  props_guid="$(grep -oP '(?<=<PluginGuid>)[^<]+' Directory.Build.props | head -1 | lower)"
  found_in["$props_guid"]+=" Directory.Build.props"
fi

for file in "${guid_files[@]}"; do
  if [ ! -f "$file" ]; then
    error "$file is listed in guid-files but does not exist."
    continue
  fi
  mapfile -t guids < <(grep -Eoh "$guid_re" "$file" | lower | sort -u)
  if [ "${#guids[@]}" -ne 1 ]; then
    error "$file must name exactly one GUID, the plugin's; it names ${#guids[@]}: ${guids[*]:-none}."
    continue
  fi
  found_in["${guids[0]}"]+=" $file"
done

if [ "${#found_in[@]}" -eq 0 ]; then
  if [ "${#guid_files[@]}" -eq 0 ]; then
    warning "No guid-files are declared, so nothing checks that Plugin.cs and the config page agree with ${manifests[0]}."
  fi
  plugin_guid="$(jq -r '.[0].guid // empty' "${manifests[0]}" | lower)"
elif [ "${#found_in[@]}" -gt 1 ]; then
  error "The plugin GUID is not the same everywhere it is written down:"
  for guid in "${!found_in[@]}"; do
    echo "  ${guid}:${found_in[$guid]}" >&2
  done
  exit 1
else
  plugin_guid="${!found_in[*]}"
fi

if ! [[ "$plugin_guid" =~ ^${guid_re}$ ]] || [ "$plugin_guid" = "00000000-0000-0000-0000-000000000000" ]; then
  error "No valid plugin GUID found (got '${plugin_guid}')."
  exit 1
fi

# --- The catalogue files --------------------------------------------------------------

for manifest in "${manifests[@]}"; do
  if ! jq -e 'type == "array"' "$manifest" > /dev/null 2>&1; then
    error "$manifest is not a JSON array of catalogue entries."
    continue
  fi

  count="$(jq --arg guid "$plugin_guid" '[.[] | select((.guid // "" | ascii_downcase) == $guid)] | length' "$manifest")"
  if [ "$count" -ne 1 ]; then
    error "$manifest has $count entries for $plugin_guid; it needs exactly one."
  fi

  duplicates="$(jq -r 'group_by(.guid // "" | ascii_downcase)[] | select(length > 1) | .[0].guid' "$manifest")"
  if [ -n "$duplicates" ]; then
    error "$manifest lists the same GUID more than once: $duplicates"
  fi

  # The catalogue matches a source to its plugins by the repository the imageUrl names.
  image_url="$(jq -r --arg guid "$plugin_guid" \
    '.[] | select((.guid // "" | ascii_downcase) == $guid) | .imageUrl // empty' "$manifest" | head -1)"
  if [ -n "$image_url" ] && [[ "$(printf '%s' "$image_url" | lower)" != "https://raw.githubusercontent.com/${repository_lower}/"* ]]; then
    error "$manifest's imageUrl ($image_url) does not point at ${repository}."
  fi
done

# --- Nobody else's --------------------------------------------------------------------

for entry in "${known_taken[@]}"; do
  read -r guid owner name <<< "$entry"
  if [ "$guid" = "$plugin_guid" ] && [ "$(printf '%s' "$owner" | lower)" != "$repository_lower" ]; then
    error "Plugin GUID $plugin_guid belongs to ${name} (${owner})."
  fi
done

if [ "$remote" = true ]; then
  for url in "${remote_manifests[@]}"; do
    if ! catalogue="$(curl -fsSL --max-time 30 "$url")"; then
      warning "Could not fetch $url; it was not checked for a GUID collision."
      continue
    fi
    # An entry there that points back at this repository is this plugin, not a collision.
    if jq -e --arg guid "$plugin_guid" --arg own "$repository_lower" '
        any(.[]; (.guid // "" | ascii_downcase) == $guid
          and ([.imageUrl // "", (.versions // [])[].sourceUrl // ""] | join(" ") | ascii_downcase
               | contains($own) | not))' <<< "$catalogue" > /dev/null; then
      error "Plugin GUID $plugin_guid is already published by another plugin in $url."
    fi
  done
fi

if [ "$errors" -gt 0 ]; then
  exit 1
fi

echo "Plugin GUID $plugin_guid is consistent across${found_in[$plugin_guid]:- ${manifests[0]}} and ${manifests[*]}, and no other plugin uses it."
