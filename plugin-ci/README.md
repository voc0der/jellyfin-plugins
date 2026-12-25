# Shared plugin CI

Every plugin in the catalogue builds, tests, scans and releases with the same workflows, kept
here so a fix lands in all of them at once. Before this, each plugin had its own copy, and
fixes made in one were not copied to the others: seven plugins kept a release process three
others had already fixed, and one plugin's tests had stopped running altogether.

A plugin's own workflows now say only what is particular to it: their triggers, the
workflows Renovate waits on, and a few inputs. The work happens here.

| Workflow | Called from the plugin's | Does |
| --- | --- | --- |
| [`plugin-release.yml`](../.github/workflows/plugin-release.yml) | `release.yml` | Builds, tests and packages every pull request and push; releases a merge labelled `release` |
| [`plugin-lint.yml`](../.github/workflows/plugin-lint.yml) | `lint.yml` | Workflow, GUID and route checks, formatting, tests with coverage, page scripts |
| [`plugin-codeql.yml`](../.github/workflows/plugin-codeql.yml) | `codeql.yml` | CodeQL over the C#, the page scripts and the workflows |
| [`plugin-renovate.yml`](../.github/workflows/plugin-renovate.yml) | `renovate.yml` | Runs Renovate as the Renovate GitHub App |

The scripts beside this file do the work those workflows describe. Each workflow checks this
repository out at its own commit (`job.workflow_sha`), so the scripts always match the
workflow that runs them.

## What a plugin provides

**`build.sh`** at the repository root. It runs the tests, builds the plugin and leaves exactly
one archive in `artifacts/`: a single top-level folder holding the plugin's assemblies and a
`meta.json`. It takes the version from `VERSION` and, when set, writes `BUILD_TAG` into the
archive as `BUILD_TAG.txt`. It must run locally the same way, so `./build.sh` is how you build
an installable archive by hand.

**`meta.json` in the archive**, whose `guid` and `name` match the plugin's catalogue entry, whose
`version` is the build's, and whose `targetAbi` is the oldest Jellyfin the plugin installs on. The
release copies `targetAbi` into the catalogue from the archive, so it is declared once, in the
project, next to the Jellyfin packages the plugin compiles against: `<JellyfinTargetAbi>` in the
project file or `Directory.Build.props`. Moving those packages is when to decide whether it moves.

**A catalogue file**, `manifest.json` by default, with exactly one entry for the plugin's GUID.

**`.github/routes.txt`**, if the plugin adds routes to Jellyfin: each one, and who may call it.
[`check-routes.py`](check-routes.py) writes it.

**Its triggers**, in four short workflows. The `name:` of each matters: Renovate's list refers to
workflows by name, and `Build and Release` is how the release concurrency is found.

## Calling the workflows

The plugins call the workflows at `main`. A change merged here reaches every plugin on its next
run, which is why [Shared CI](../.github/workflows/shared-ci.yml) tests the scripts and lints the
workflows on every pull request first.

### `release.yml`

```yaml
name: Build and Release

on:
  push:
    branches: [ main ]
  pull_request:
    branches: [ main ]

permissions:
  contents: write
  pull-requests: read  # the release label is read off the merged pull request

# One release at a time, and every one of them: see plugin-ci/check-workflows.py.
concurrency:
  group: release-${{ github.ref }}
  cancel-in-progress: false
  queue: max

jobs:
  release:
    uses: voc0der/jellyfin-plugins/.github/workflows/plugin-release.yml@main
    with:
      guid-files: Plugin.cs Configuration/configPage.html
    secrets:
      plugin-repo-token: ${{ secrets.PLUGIN_REPO_TOKEN }}
```

| Input | Default | |
| --- | --- | --- |
| `guid-files` | none | Files that must each name the plugin GUID and no other, such as `Plugin.cs` and the config page. `Directory.Build.props` joins them when it declares `<PluginGuid>`. |
| `manifests` | `manifest.json` | The plugin's catalogue files. Each gets every release; the first is the one release notes point at and the others copy its description. |
| `first-release-base` | none | The commit or tag the changelog starts after while no release tag is reachable, for a plugin whose earlier history is not its own or whose last release was tagged differently. |
| `dotnet-version` | `11.0.x` | The SDK to build with. |

A merged pull request labelled `release` is released; anything else is built as a develop
build, versioned `0.0.0.<pull request>` so it can never outrank a release in a server's plugin
list, and kept as the run's artifact for installing by hand.

A release is numbered from the latest release tag reachable from `main`, or from the
`<Version>` floor in `Directory.Build.props` or the root project file if that is newer, with
the revision bumped. Raise the floor to start a new release line. Release tags are the bare
version, without a `v`.

The `build` job runs the plugin's code with a read-only token. Only `publish`, which never runs
`build.sh`, can write: it creates the release at the commit that was built, downloads the
archive back to prove the upload, and only then adds it to the catalogue, so a failed release
never leaves the catalogue advertising a download that 404s.

### `lint.yml`

```yaml
name: Lint

on:
  pull_request:
    branches: [ main ]
  push:
    branches: [ main ]

permissions:
  contents: read

jobs:
  lint:
    uses: voc0der/jellyfin-plugins/.github/workflows/plugin-lint.yml@main
    with:
      guid-files: Plugin.cs Configuration/configPage.html
      format-projects: tests/Example.Tests/Example.Tests.csproj
      test-projects: tests/Example.Tests/Example.Tests.csproj
      page-scripts: Configuration/configPage.html
```

| Input | Default | |
| --- | --- | --- |
| `guid-files`, `manifests` | | As for the release. |
| `format-projects` | none | Projects held to `dotnet format` besides the root one, such as a test project the root project does not include. |
| `test-projects` | the root | Test projects to run. Coverage is collected and summarised for each. |
| `coverage-minimum` | none | Line coverage, in percent, each test project's report must reach. Without it coverage is reported, not enforced. |
| `page-scripts` | none | JavaScript and HTML files the plugin serves. Each must parse; for HTML, each inline script. |
| `node-tests` | none | Paths to run with `node --test`. |
| `node-version` | `26` | Node.js for the two above. |
| `extra-checks` | none | Commands only this plugin needs, run last. |
| `dotnet-version` | `11.0.x` | |

The workflow check fails when:

- a workflow that runs on pull requests is missing from `renovate.yml`'s `workflow_run` list, so its result would never wake Renovate to merge, or the list names a workflow that no longer exists;
- `Build and Release` would let a labelled merge go without its release: it needs a concurrency group, `cancel-in-progress: false` and `queue: max`;
- a workflow does not state its token's permissions.

The route check reads the plugin's controllers and works out who Jellyfin lets call each route:
anyone, any signed-in user, or administrators only. It fails when that differs from
`.github/routes.txt`, so a removed `[Authorize]` attribute or a new open route shows up in the pull
request as a changed line. It says nothing about checks a route makes in its own code.

### `codeql.yml`

```yaml
jobs:
  analyze:
    uses: voc0der/jellyfin-plugins/.github/workflows/plugin-codeql.yml@main
```

with `permissions: { actions: read, contents: read, security-events: write }`. `languages`
defaults to `["csharp", "javascript", "actions"]`; drop `javascript` for a plugin without pages,
since a language with no source fails the scan. Each language's job goes red while code
scanning holds an open alert from it on the run's ref, whatever the alert's severity; one
dismissed there as a false positive or won't fix stops counting. `fail-on-findings: false`
only reports them instead.

`actions/unpinned-tag` flags any reusable workflow called at a branch, which every plugin's
call to these workflows is, on purpose. The scan drops exactly those results and keeps the
rule for every other action and workflow.

### `renovate.yml`

```yaml
jobs:
  renovate:
    uses: voc0der/jellyfin-plugins/.github/workflows/plugin-renovate.yml@main
    with:
      app-client-id: ${{ vars.RENOVATE_APP_CLIENT_ID }}
    secrets:
      app-private-key: ${{ secrets.RENOVATE_APP_PRIVATE_KEY }}
```

The plugin's `renovate.yml` keeps the schedule, the `workflow_run` list and the concurrency
group. Its Renovate config should leave this repository's workflows alone, since they are
called at a branch rather than a version:

```json5
{
  matchPackageNames: ['voc0der/jellyfin-plugins'],
  enabled: false,
}
```

## Running the checks locally

From a plugin's root, with this repository checked out beside it:

```bash
GUID_FILES="Plugin.cs Configuration/configPage.html" ../jellyfin-plugins/plugin-ci/check-guid.sh --remote
python3 ../jellyfin-plugins/plugin-ci/check-workflows.py
python3 ../jellyfin-plugins/plugin-ci/check-routes.py          # --write after an intended change
VERSION=1.0.0.1 ./build.sh && ../jellyfin-plugins/plugin-ci/check-archive.sh 1.0.0.1
```

And here, the scripts' own tests:

```bash
python3 -m unittest discover -s plugin-ci/tests
```

Shared CI also holds them to 100% line coverage;
[CONTRIBUTING.md](../CONTRIBUTING.md#test-coverage) says how to measure it.
