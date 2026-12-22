# Contributing to Jellyfin Plugins

This repository is a **catalogue**, not a plugin. Nothing here is compiled or shipped to a
Jellyfin server. It fetches each plugin's own manifest, merges them into one `manifest.json`,
and publishes that at a single repository URL so users add one URL instead of five.

The plugins themselves live in their own repositories. Code changes belong there.

It also holds the CI every plugin shares: the reusable workflows in
`.github/workflows/plugin-*.yml` and the scripts in `plugin-ci/` that build, test, scan and
release each plugin. See [`plugin-ci/README.md`](plugin-ci/README.md).

## Getting Started

```bash
git clone https://github.com/voc0der/jellyfin-plugins
cd jellyfin-plugins
```

Needs `bash`, `curl` and `jq`. The screenshot tooling additionally needs `docker` and `node`,
but nothing else does.

## Generated files

**`manifest.json` and the plugin table in `README.md` are generated. Do not edit them by hand.**

Both are rebuilt from `sources.txt` by CI, so a hand edit is silently reverted on the next run.
To change what the catalogue publishes, change `sources.txt` and let the workflow regenerate.

| File | Role |
|---|---|
| `sources.txt` | **The input.** One plugin manifest URL per line. `#` comments and blank lines are ignored. |
| `manifest.json` | Generated. The merged catalogue Jellyfin actually fetches. |
| `README.md` | Generated between the `<!-- BEGIN PLUGIN TABLE -->` / `<!-- END PLUGIN TABLE -->` markers. Prose outside them is hand-written and preserved. |
| `projects.txt` | A note of where each plugin is checked out locally. Not used by any script. |
| `screenshots/` | Renders each plugin's config page. See `screenshots/README.md`. |
| `scripts/` | The two generators, the publisher CI calls, the catalogue audit, the screenshot wrapper, the shell coverage tool, and their tests. |
| `plugin-ci/` | The scripts behind the shared plugin workflows, and their tests. |
| `.github/workflows/plugin-*.yml` | The reusable workflows every plugin's CI calls. |

## Building the catalogue locally

```bash
scripts/build-manifest.sh sources.txt generated-manifest.json
scripts/build-readme.sh sources.txt generated-manifest.json README.md
```

`build-manifest.sh` fetches every URL in `sources.txt` and refuses to produce a catalogue if
any source is not a non-empty JSON array whose entries each carry a non-empty `guid` and
`name`, or if two sources publish the same GUID. That last check is the one that matters:
two entries with one GUID make Jellyfin's behaviour undefined, so it fails the build instead.

`build-readme.sh` rewrites only the region between the table markers, and fails if either
marker is missing or duplicated.

`publish-catalogue.sh` is what CI runs: it wraps both generators in the commit-and-push retry
described below. It is not needed for a local build, but running it locally does commit and
push, so prefer the two generators above when you only want to see the output.

Rows follow `sources.txt` rather than the manifest, because one source may publish several
plugins. Each source is matched to its plugins by the `owner/repo` it was fetched from.

## How CI works

The catalogue is published by one workflow, `.github/workflows/update-manifest.yml`. It
regenerates `manifest.json` and the README table, and commits the result as
`chore: update plugin catalogue`. If nothing changed, it exits without committing.

It runs on three triggers:

| Trigger | When |
|---|---|
| `repository_dispatch` (`plugin-updated`) | A plugin repository finished a release and notified this one. This is the normal path. |
| `push` to `main` | Only when `README.md`, `manifest.json`, `sources.txt`, `scripts/*.sh` or the workflow itself changes. |
| `schedule` (daily) | A safety net, not the normal path. See below. |
| `workflow_dispatch` | Manual, from the Actions tab or `gh workflow run update-manifest.yml`. |

Runs share a concurrency group and do not cancel each other. A dispatch only means "something
changed", and every run rebuilds every source from scratch rather than trusting the caller, so
a burst of pending runs is safe to collapse.

### Releasing several plugins at once

That burst is the case the workflow is built around, and three separate things can go wrong
when plugins release within seconds of each other:

**The runs collide on `main`.** Each run commits and pushes, and a push is rejected whenever
`main` moved underneath it — either another run in the burst published first, or the checkout
predates a commit the git backend had not finished replicating. A bare `git push` then fails
the run and drops the update. `publish-catalogue.sh` instead retries: on a rejection it fetches
`main`, resets onto it, **regenerates from the sources**, and pushes again, up to five times
with a growing backoff. Rebuilding on each attempt is what makes the retry safe — the catalogue
is derived entirely from the sources, so there is nothing to conflict over, and whichever run
pushes last still publishes a catalogue built from every source.

**The sources read stale.** `raw.githubusercontent.com` is an edge cache serving `max-age=300`,
and a query string does not bust it. The first run of a burst warms that cache with each
plugin's *pre-release* manifest, so a later run can read a copy older than the release it was
dispatched for and publish a catalogue silently missing a version — with no further dispatch
coming to correct it. So `build-manifest.sh` reads each source through the contents API, which
resolves the ref itself, whenever `GITHUB_TOKEN` is set. If that read fails for any reason it
falls back to the raw URL, so the worst case is the old behaviour rather than a failed build.

**The burst publishes twice.** A dispatched run waits `SETTLE_SECONDS` before rebuilding. The
rest of the burst arrives during that pause and collapses into the single pending run the
concurrency group allows, so five releases produce one complete catalogue commit rather than a
partial one per plugin. The pending run still executes, finds nothing changed, and exits.

Because dispatches are collapsed, a failure in the *last* run of a burst would otherwise leave
the catalogue stale until something dispatched it by hand. The daily scheduled run exists only
to close that gap; it is a no-op whenever the catalogue is already correct.

### Auditing what the catalogue serves

A release proves its own archive before advertising it, but nothing re-checks the versions
already published, and they can go wrong with nobody committing anything: a deleted release, a
re-uploaded asset, a retagged commit. `.github/workflows/audit-catalogue.yml` runs
`scripts/audit-catalogue.sh` weekly, by hand, and on pull requests that change it or
`sources.txt`. For every plugin in `sources.txt`, every `manifest*.json` it publishes, and every
version in those, it downloads the archive and checks:

- that the advertised MD5 is the MD5 of the bytes served;
- that the archive is one folder, holding none of the server's assemblies;
- that any `meta.json` agrees with the entry;
- that the assembly was built from the commit its release tag points at, or differs from it
  only by catalogue files.

A failure names the entry. Remove it, or republish a byte-for-byte build of the tagged commit.
It runs locally the same way:

```bash
scripts/audit-catalogue.sh
python3 -m unittest discover -s scripts/tests
```

### Shared plugin CI

The plugins call `.github/workflows/plugin-*.yml` at `main`, so a change merged here reaches
every plugin on its next run, with no pull request in the plugin's repository. That makes this
repository's own checks the only gate in front of all of them.
`.github/workflows/shared-ci.yml` runs on every pull request and push to `main`: shellcheck over
the scripts, the tests in `plugin-ci/tests` and `scripts/tests` with their
[coverage](#test-coverage), `plugin-ci/check-workflows.py` over this repository's workflows, and
actionlint over all of them. A change to a shared workflow that a plugin will exercise
differently from these tests, such as the publish half of a release, is worth trying from one
plugin's pull request first, calling the branch instead of `main`.

### Test coverage

Shared CI fails when the tests cover less than 99.5% of the lines of the Python scripts, or of
the shell scripts, in `plugin-ci/` and `scripts/`. That is the floor the plugins hold their C#
to, and the same script enforces it. To measure it yourself, from the root:

```bash
python3 -m venv --system-site-packages ~/.venvs/jellyfin-plugins
. ~/.venvs/jellyfin-plugins/bin/activate
pip install -r scripts/requirements.txt PyYAML

rm -rf coverage
for suite in plugin-ci/tests scripts/tests; do
  scripts/shell-coverage.py coverage/shell plugin-ci/*.sh scripts/*.sh -- \
    coverage run -m unittest discover -s "$suite"
done
coverage combine && coverage xml && coverage report --show-missing
python3 plugin-ci/coverage.py coverage --minimum 99.5 --title Coverage
```

`scripts/shell-coverage.py` measures the shell scripts. It lists each script's lines that did
not run. A line counts as run when any statement starting on it did, so `[ -n "$x" ] || exit 1`
on one line counts even if it never exits. The jq, awk and Python programs inside the scripts
are part of the statement that runs them and are not measured on their own. Neither is the
screenshot harness in `screenshots/`: it needs Docker and a browser, and nothing in CI runs it.

### Code scanning and dependency updates

`.github/workflows/codeql.yml` runs CodeQL over the workflows and the screenshot harness on
pushes and pull requests to `main`, and weekly. The shell scripts are not covered; CodeQL has
no extractor for them, which is what shellcheck in Shared CI is for. The query suite is set in
`.github/codeql/codeql-config.yml`. Every action is pinned to a full commit SHA, with its version
in a comment, and Renovate keeps both current (`helpers:pinGitHubActionDigests`), so
`actions/unpinned-tag` stays on: an alert from it is a new unpinned reference, not churn. The
pins matter beyond this repository: the SSO plugin refuses any action not pinned to a SHA, and
that includes the actions inside the shared workflows it calls. One rule is filtered out of
the results, `actions/untrusted-checkout/medium` on `.github/workflows/plugin-*.yml` only: it
takes the shared workflows fetching their own scripts at `job.workflow_sha` for a checkout of
a pull request's head, by the `sha` in the name. `codeql.yml` says why next to the filter.

Renovate (`.github/workflows/renovate.yml`, which runs the same shared job as the plugins,
configured in `.github/renovate.json5`) keeps the GitHub Actions, the coverage tools in
`scripts/requirements.txt` and the screenshot harness's npm packages up to date. An Actions
bump here is a bump for every plugin. Minor and patch updates merge on their own once every
check passes and the release is 3 days old (7 for the screenshot harness). Majors wait for approval on the Dependency Dashboard issue. Security
fixes skip the wait: Renovate opens them from the repository's Dependabot alerts and from
osv.dev, and Dependabot's own security-update PRs are off so each fix arrives once. Leave the
skip marker off when merging an Actions bump by hand: `update-manifest.yml` has no pull
request trigger, so the push that lands the bump is the first run of the bumped action, and a
marked merge defers that to the next daily run. Nothing in CI runs the screenshot harness at
all, so read the notes in `.github/renovate.json5` before relying on a Playwright bump.

## The CI skip marker

GitHub matches the skip marker **anywhere in a commit message — subject or body**, not just the
first line. Two consequences, both of which have already caused real incidents here:

- **Never write the marker in prose.** A commit body explaining that a change is *not* skipped
  will skip it, and no build runs. If you need to talk about it, describe it without spelling it.
- **Do not mark a `sources.txt` change as skipped.** The catalogue is regenerated by the very
  workflow being skipped, so the published manifest silently keeps the old contents until
  someone dispatches a run by hand.

Documentation-only changes here should carry the marker. Changes to `sources.txt` or the
generators should not.

## Screenshots

`screenshots/README.md` is the reference; it covers why a real Jellyfin container is required,
how the config page is grafted onto a dashboard route, and what breaks if you change the
injection. In short:

```bash
scripts/capture-screenshots.sh                     # all plugins
scripts/capture-screenshots.sh --only=seerr-proxy  # one plugin
scripts/capture-screenshots.sh --keep              # reuse the container between runs
```

The PNGs are written **into each plugin's own repository**, not this one. Review and commit
them there. Nothing in this repository stores an image.

Screenshot output is deterministic — the stubbed values in `screenshots/plugins.json` decide
exactly what is rendered — so re-running should not churn the files in git. If it does,
something changed in the page, not in the harness.

## Adding a plugin to the catalogue

1. Add its manifest URL to `sources.txt`.
2. Add its local checkout path to `projects.txt`.
3. Optionally add a `screenshots/plugins.json` entry so its config page is captured.
4. Push **without** the skip marker, so the catalogue rebuilds.

## Renaming or retiring a plugin

Two names in a plugin's manifest are paths rather than labels, and Jellyfin derives real
locations from them:

- the **assembly name** decides the configuration file, `plugins/configurations/<assembly>.xml`
- the manifest **`name`** decides the install directory, `plugins/<name>_<version>`

Changing either one strands existing installations: a changed assembly name orphans everyone's
settings, and a changed manifest name makes the new version install *beside* the old one rather
than replacing it, leaving two copies of the same plugin loaded at once. Rebrand a plugin by
publishing it under a **new GUID** as a separate entry, and freeze the old entry rather than
renaming it in place. The repository name and the display name are free to change; those two
fields are not.

When a plugin repository is renamed, `sources.txt` carries a URL and follows the rename, while
`projects.txt` and `screenshots/plugins.json` carry working-copy paths and follow the local
directory instead. They move at different times.

## Reporting Issues

- Search existing issues before opening a new one
- For a problem with a specific plugin, open the issue on that plugin's repository
- For a problem with the catalogue itself, include the repository URL you added to Jellyfin

## Rules

- Keep branches, commits, and PRs focused. Do not mix unrelated local changes into the same PR.
- Use semantic names by default.

## Naming

- Branches: `fix/<scope>-<summary>`, `feat/<scope>-<summary>`, `refactor/<scope>-<summary>`
- Commits: `fix(scope): summary`, `feat(scope): summary`, `refactor(scope): summary`
- PR titles: `fix(scope): summary`, `feat(scope): summary`, `refactor(scope): summary`

## Pull Requests

- Keep changes focused and minimal
- Run `scripts/build-manifest.sh` and `scripts/build-readme.sh` locally before submitting
- Do not commit regenerated `manifest.json` or `README.md` table output; let CI produce it
- Describe what your PR changes and why

## LLM Disclosure

This project uses LLM-assisted development. Contributions generated with AI assistance
are welcome, but please review and test all code before submitting.
