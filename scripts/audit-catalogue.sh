#!/usr/bin/env bash
#
# Audits every version every plugin's catalogue still advertises against the archive it
# actually serves.
#
# A release verifies its *new* asset before advertising it, which stops the next entry
# going wrong. It says nothing about the ones already published: Restore User Data After
# Move 1.0.0.4 sat in its manifest for months advertising an MD5 no download had ever
# hashed to, and the archive behind it held a build from before the tag it was attached
# to. Nothing in CI could have noticed, because nothing looked back. This was that
# plugin's own audit; it lives here now so it looks back over every plugin.
#
# For every plugin in the sources list, every catalogue file it publishes (manifest*.json
# at the root of its repository), and every version in those, it fetches the URL the
# catalogue publishes and asks whether the catalogue told the truth about it:
#
#   * the download exists, and the advertised MD5 is the MD5 of the bytes served;
#   * the archive is one top-level folder, holding the plugin's assemblies and none of the
#     server's: a second copy of a host assembly gives the plugin its own copy of types the
#     server owns;
#   * meta.json, when the archive has one, agrees with the entry's GUID, version and
#     targetAbi (older archives have none, and Jellyfin writes one from the catalogue);
#   * each plugin assembly's informational version names the entry's version, and the commit
#     it was built from is the commit the release tag points at, or differs from it only by
#     catalogue files.
#
# The last one tells a stale checksum from materially different code: correcting the hash
# on 1.0.0.4 would have published older code under a newer tag and changelog. It is also the
# one that goes quiet on its own, since some builds were made from commits no branch or tag
# reaches, so it fetches those by SHA and treats anything it still cannot establish as a
# failure. An audit that reports a number larger than what it checked is worse than none.
#
#   scripts/audit-catalogue.sh                       every plugin in sources.txt
#   scripts/audit-catalogue.sh other-sources.txt     another list, same format
#   scripts/audit-catalogue.sh --allow-unverified-provenance
#                                                    downgrade unreachable history to a
#                                                    warning, and say so
#
# GITHUB_TOKEN, when set, is used for the GitHub API. Exit status is the result: 0 means
# every advertised entry matched its download.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

CACHE="${AUDIT_CACHE:-${TMPDIR:-/tmp}/jellyfin-catalogue-audit}"
API="${GITHUB_API_URL:-https://api.github.com}"
GIT_BASE="${AUDIT_GIT_BASE:-https://github.com}"

STRICT=1
SOURCES=sources.txt
for arg in "$@"; do
    case "$arg" in
        --allow-unverified-provenance) STRICT=0 ;;
        -*) echo "unknown option: $arg" >&2; exit 2 ;;
        *) SOURCES="$arg" ;;
    esac
done

if [ -t 1 ]; then
    C_RED=$'\033[31m'; C_GREEN=$'\033[32m'; C_YELLOW=$'\033[33m'
    C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'; C_OFF=$'\033[0m'
else
    C_RED=''; C_GREEN=''; C_YELLOW=''; C_BOLD=''; C_DIM=''; C_OFF=''
fi

FAILURES=0
CHECKED=0
SKIPPED=0
PROBLEMS=()
CURRENT=""
CATALOGUE=""

fail() {
    FAILURES=$((FAILURES + 1))
    PROBLEMS+=("$CURRENT: $1")
    printf '   %s- %s%s\n' "$C_RED" "$*" "$C_OFF"
}
ok()   { printf '   %s+%s %s\n' "$C_GREEN" "$C_OFF" "$*"; }
info() { printf '   %s%s%s\n' "$C_DIM" "$*" "$C_OFF"; }

# Unresolvable provenance. Counted either way, so the summary can never claim more than
# was actually checked; fatal unless the caller opted out.
unverified() {
    SKIPPED=$((SKIPPED + 1))
    if [ "$STRICT" -eq 1 ]; then
        fail "$*
     Pass --allow-unverified-provenance if the history genuinely cannot be reached; the
     summary will then say how much went unchecked."
    else
        printf '   %s? %s%s\n' "$C_YELLOW" "$*" "$C_OFF"
    fi
}

for tool in curl jq unzip md5sum git; do
    command -v "$tool" >/dev/null || { echo "missing required tool: $tool" >&2; exit 2; }
done

mkdir -p "$CACHE/archives" "$CACHE/git"

api() {
    local args=(-fsSL --retry 2 -H 'Accept: application/vnd.github+json')
    if [ -n "${GITHUB_TOKEN:-}" ]; then
        args+=(-H "Authorization: Bearer $GITHUB_TOKEN")
    fi
    curl "${args[@]}" "$@"
}

# A blobless clone of a plugin's repository: trees and commits, which is all a diff of
# file names needs, without every file it ever held.
repo_dir() {
    local repo=$1 dir="$CACHE/git/${1//\//__}"
    if [ ! -d "$dir" ]; then
        git clone --quiet --bare --filter=blob:none "$GIT_BASE/$repo.git" "$dir" 2>/dev/null \
            || { rm -rf "$dir"; return 1; }
    fi
    printf '%s\n' "$dir"
}

# The commit a release tag points at, fetching the tag if the clone lacks it.
tag_commit() {
    local dir=$1 tag=$2
    git -C "$dir" rev-parse -q --verify "refs/tags/$tag^{commit}" 2>/dev/null && return 0
    git -C "$dir" fetch --quiet --no-tags origin "refs/tags/$tag:refs/tags/$tag" 2>/dev/null || true
    git -C "$dir" rev-parse -q --verify "refs/tags/$tag^{commit}" 2>/dev/null || true
}

# Whether a commit object is available, fetching it by SHA if it is not. Some published
# builds were made from commits no branch or tag reaches any more, so a clone does not
# bring them; GitHub still serves them when asked for by name.
have_commit() {
    local dir=$1 commit=$2
    git -C "$dir" cat-file -e "$commit^{commit}" 2>/dev/null && return 0
    git -C "$dir" fetch --quiet --no-tags origin "$commit" 2>/dev/null || true
    git -C "$dir" cat-file -e "$commit^{commit}" 2>/dev/null
}

audit_entry() {
    local repo=$1 guid=$2 version=$3 url=$4 checksum=$5 abi=$6 archive
    archive="$CACHE/archives/$(printf '%s' "$url" | md5sum | cut -c1-16).zip"

    CHECKED=$((CHECKED + 1))
    CURRENT="$CATALOGUE $version"
    printf '\n%s%s %s%s\n' "$C_BOLD" "$CATALOGUE" "$version" "$C_OFF"

    if [ ! -s "$archive" ] && ! curl -fsSL --retry 2 -o "$archive" "$url" 2>/dev/null; then
        rm -f "$archive"
        fail "the published sourceUrl could not be fetched: $url"
        return
    fi

    local actual
    actual=$(md5sum "$archive" | awk '{print $1}')
    if [ "$actual" != "$checksum" ]; then
        fail "checksum mismatch: the catalogue advertises $checksum, the download hashes to $actual.
     Jellyfin refuses this install; bypassing the check installs unreviewed bytes."
        return
    fi
    ok "the advertised checksum is the checksum of the bytes served"

    # One top-level folder, which is what Jellyfin's installer extracts into the plugins
    # directory.
    local folders folder files
    folders=$(unzip -Z1 "$archive" | cut -d/ -f1 | LC_ALL=C sort -u)
    files=$(unzip -Z1 "$archive" | grep -v '/$' || true)
    if [ "$(printf '%s\n' "$folders" | grep -c .)" -ne 1 ] || ! grep -q / <<< "$files"; then
        fail "the archive is not one top-level folder:
$(printf '%s\n' "$folders" | sed 's/^/       /')"
        return
    fi
    folder=$folders

    local plugin_dlls host_dlls
    plugin_dlls=$(grep -E "^$folder/Jellyfin\.Plugin\.[^/]+\.dll$" <<< "$files" || true)
    host_dlls=$(grep -P "^$folder/(MediaBrowser\.|Emby\.|Jellyfin\.(?!Plugin\.)|System\.|Microsoft\.(AspNetCore|Extensions|EntityFrameworkCore|Data\.Sqlite)\b)[^/]*\.dll$" <<< "$files" || true)
    if [ -z "$plugin_dlls" ]; then
        fail "the archive holds no Jellyfin.Plugin.*.dll"
        return
    fi
    if [ -n "$host_dlls" ]; then
        fail "the archive ships the server's own assemblies:
$(printf '%s\n' "$host_dlls" | sed 's/^/       /')"
    else
        ok "the archive is one folder holding the plugin's assemblies and none of the server's"
    fi

    if grep -qx "$folder/meta.json" <<< "$files"; then
        local meta
        meta=$(unzip -p "$archive" "$folder/meta.json")
        local field want got
        for field in guid version targetAbi; do
            case "$field" in
                guid) want=$guid ;;
                version) want=$version ;;
                targetAbi) want=$abi ;;
            esac
            got=$(jq -r --arg f "$field" '.[$f] // "" | ascii_downcase' <<< "$meta" 2>/dev/null || echo "(unreadable)")
            if [ "$got" != "$(printf '%s' "$want" | tr '[:upper:]' '[:lower:]')" ]; then
                fail "the packaged meta.json says $field '$got', the catalogue says '$want'"
            fi
        done
        ok "the packaged meta.json was checked against the entry"
    else
        info "no meta.json in this archive; Jellyfin writes one from the catalogue on install"
    fi

    # The assemblies' own account of what they are. The commit hash is read first, on its
    # own, because it is the half of the stamp that can be read out of raw binary
    # unambiguously: the version sits in a length-prefixed blob whose length byte can be an
    # ASCII digit. The version is then checked by asking whether the assembly contains this
    # entry's version joined to that commit, so "1.0.0.1+sha" never matches "1.0.0.11+sha".
    local dll built_commit="" commit stamp_problem=""
    local tmp="$CACHE/assembly.dll"
    while IFS= read -r dll; do
        unzip -p "$archive" "$dll" > "$tmp"
        commit=$(grep -aoP '(?<=\+)[0-9a-f]{40}' "$tmp" | head -1 || true)
        if [ -z "$commit" ]; then
            stamp_problem="${dll##*/} carries no source-revision stamp, so it cannot be traced to a commit"
            break
        fi
        if ! grep -aqF "$version+$commit" "$tmp"; then
            fail "${dll##*/} does not identify itself as $version; it was built from ${commit:0:12} under another version"
        fi
        if [ -n "$built_commit" ] && [ "$commit" != "$built_commit" ]; then
            fail "the archive's assemblies were built from different commits (${built_commit:0:12}, ${commit:0:12})"
        fi
        built_commit=$commit
    done <<< "$plugin_dlls"
    rm -f "$tmp"

    if [ -n "$stamp_problem" ]; then
        unverified "$stamp_problem"
        return
    fi
    ok "the plugin's assemblies identify themselves as $version, built from ${built_commit:0:12}"

    local url_repo tag dir tagged
    url_repo=$(sed -nE 's#^https://github\.com/([^/]+/[^/]+)/releases/download/.*#\1#p' <<< "$url")
    tag=$(sed -nE 's#^https://github\.com/[^/]+/[^/]+/releases/download/([^/]+)/.*#\1#p' <<< "$url")
    if [ "${url_repo,,}" != "${repo,,}" ] || [ -z "$tag" ]; then
        fail "the sourceUrl is not a release of $repo: $url"
        return
    fi

    if ! dir=$(repo_dir "$repo"); then
        unverified "$repo could not be cloned, so the built commit cannot be checked against tag $tag"
        return
    fi

    tagged=$(tag_commit "$dir" "$tag")
    if [ -z "$tagged" ]; then
        unverified "release tag $tag could not be resolved, so the built commit cannot be checked against it"
        return
    fi

    if [ "$built_commit" = "$tagged" ]; then
        ok "the archive was built from the commit tag $tag points at"
        return
    fi

    if ! have_commit "$dir" "$built_commit"; then
        unverified "the archive was built from ${built_commit:0:12}, which could not be obtained, so its difference from tag $tag cannot be read"
        return
    fi

    # A tag a commit or so from the build is the norm for releases made before the
    # workflows passed --target: `gh release create` tagged main's tip, which was a
    # catalogue commit. That difference is the catalogue describing itself and changes
    # nothing an operator installs. Anything else is an archive holding other code than
    # the tag and changelog describe.
    local drift
    drift=$(git -C "$dir" diff --name-only "$built_commit" "$tagged" -- . ':(exclude,glob)manifest*.json')
    if [ -n "$drift" ]; then
        fail "the archive was built from ${built_commit:0:12}, but tag $tag points at ${tagged:0:12},
     and the difference is more than the catalogue:
$(printf '%s\n' "$drift" | head -20 | sed 's/^/       /')
     The release notes and changelog describe the tag; the download is other code."
    else
        ok "the archive differs from tag $tag only by catalogue commits"
    fi
}

[ -f "$SOURCES" ] || { echo "no such sources list: $SOURCES" >&2; exit 2; }
info "cache: $CACHE"

while IFS= read -r source; do
    source="${source%%#*}"
    source="$(printf '%s' "$source" | tr -d '[:space:]')"
    [ -n "$source" ] || continue

    repo=$(sed -nE 's#^https://raw\.githubusercontent\.com/([^/]+/[^/]+)/.*#\1#p' <<< "$source")
    ref=$(sed -nE 's#^https://raw\.githubusercontent\.com/[^/]+/[^/]+/([^/]+)/.*#\1#p' <<< "$source")
    if [ -z "$repo" ]; then
        CURRENT="$source"
        fail "not a raw.githubusercontent.com source: $source"
        continue
    fi

    # Every catalogue the plugin publishes, not only the one this catalogue reads: a
    # server pointed at an older catalogue file still installs what it advertises.
    if ! catalogues=$(api "$API/repos/$repo/contents?ref=$ref" \
            | jq -r '.[] | select(.type == "file" and (.name | test("^manifest.*\\.json$"))) | .name'); then
        CURRENT="$repo"
        fail "could not list $repo's catalogue files"
        continue
    fi

    for name in $catalogues; do
        CATALOGUE="$repo/$name"
        printf '\n%s########## %s ##########%s\n' "$C_BOLD" "$CATALOGUE" "$C_OFF"
        if ! content=$(api -H 'Accept: application/vnd.github.raw' "$API/repos/$repo/contents/$name?ref=$ref"); then
            CURRENT="$CATALOGUE"
            fail "could not fetch $CATALOGUE"
            continue
        fi
        while IFS=$'\t' read -r guid version url checksum abi; do
            audit_entry "$repo" "$guid" "$version" "$url" "$checksum" "$abi"
        done < <(jq -r '.[] | .guid as $guid | (.versions // [])[]
                        | [$guid, .version, .sourceUrl, .checksum, .targetAbi] | @tsv' <<< "$content")
    done
done < "$SOURCES"

printf '\n'
if [ "$FAILURES" -gt 0 ]; then
    printf '%s%d problem(s) across %d advertised entries:%s\n' "$C_RED$C_BOLD" "$FAILURES" "$CHECKED" "$C_OFF"
    printf '  %s\n' "${PROBLEMS[@]%%$'\n'*}"
    printf 'Remove a broken entry, or republish a byte-for-byte build of the tagged commit and\n'
    printf 'say in the entry that the asset was replaced.\n'
    exit 1
fi

# Two numbers, never one. Entries whose provenance could not be established were still
# checked for checksum, shape and metadata, but saying "all verified" when some were never
# traced to a commit is the shape of claim that let a mismatched entry sit for months.
if [ "$SKIPPED" -gt 0 ]; then
    printf '%s%d advertised entries match the archives they serve, and %d of them were not traced to a commit.%s\n' \
        "$C_YELLOW$C_BOLD" "$CHECKED" "$SKIPPED" "$C_OFF"
    printf 'Checksum, archive shape and metadata: %d/%d. Source provenance: %d/%d.\n' \
        "$CHECKED" "$CHECKED" "$((CHECKED - SKIPPED))" "$CHECKED"
    exit 0
fi

printf '%s%d advertised entries match the archives they serve, provenance included.%s\n' \
    "$C_GREEN$C_BOLD" "$CHECKED" "$C_OFF"
