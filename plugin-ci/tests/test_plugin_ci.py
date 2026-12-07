"""Tests for the scripts every plugin's CI runs.

Each script is run the way the shared workflows run it, from the root of a throwaway
plugin repository built in a temporary directory.

    python3 -m unittest discover -s plugin-ci/tests
"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import textwrap
import unittest
import zipfile

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent
GUID = "11111111-2222-4333-8444-555555555555"
OTHER_GUID = "66666666-7777-4888-9999-aaaaaaaaaaaa"
REPOSITORY = "example/jellyfin-plugin-example"


def run(script, *args, cwd, env=None, check=None):
    environment = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ACTIONS", "GITHUB_STEP_SUMMARY")}
    environment.update(env or {})
    command = [str(SCRIPTS / script), *map(str, args)]
    result = subprocess.run(command, cwd=cwd, env=environment, capture_output=True, text=True)
    if check is not None and (result.returncode == 0) != check:
        raise AssertionError(
            f"{script} {' '.join(map(str, args))} exited {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


def git(*args, cwd):
    subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"},
    )


class Repository(unittest.TestCase):
    """A temporary directory to stand in for a plugin repository."""

    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(textwrap.dedent(text))
        return target

    def manifest(self, path="manifest.json", entries=None):
        entries = entries if entries is not None else [self.entry()]
        self.write(path, json.dumps(entries, indent=2))

    @staticmethod
    def entry(guid=GUID, name="Example", versions=None, **extra):
        return {
            "guid": guid,
            "name": name,
            "overview": "An example",
            "description": "An example plugin.",
            "owner": "example",
            "category": "General",
            "imageUrl": f"https://raw.githubusercontent.com/{REPOSITORY}/main/icon.png",
            "versions": versions if versions is not None else [],
            **extra,
        }


class CheckWorkflows(Repository):
    def workflow(self, name, text):
        self.write(f".github/workflows/{name}", text)

    def check(self):
        return run("check-workflows.py", cwd=self.root)

    def renovate(self, *listed):
        names = "\n".join(f"      - {name}" for name in listed)
        self.workflow("renovate.yml", textwrap.dedent("""\
            name: renovate
            on:
              workflow_run:
                workflows:
            {names}
                types: [completed]
                branches: ['renovate/**']
            permissions:
              contents: read
            jobs:
              renovate:
                runs-on: ubuntu-latest
                steps: []
            """).format(names=names))

    def lint(self, name="Lint"):
        self.workflow(f"{name.lower().replace(' ', '-')}.yml", f"""\
            name: {name}
            on:
              pull_request:
            permissions:
              contents: read
            jobs:
              lint:
                runs-on: ubuntu-latest
                steps: []
            """)

    def test_complete_renovate_list_passes(self):
        self.lint()
        self.renovate("Lint")
        self.assertEqual(self.check().returncode, 0)

    def test_pull_request_workflow_missing_from_renovate_list_fails(self):
        self.lint()
        self.lint("Settings page")
        self.renovate("Lint")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn('"Settings page" runs on pull requests', result.stderr)

    def test_stale_name_in_renovate_list_fails(self):
        self.lint()
        self.renovate("Lint", "PR Develop Build")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn('"PR Develop Build"', result.stderr)

    def release(self, concurrency):
        self.workflow("release.yml", textwrap.dedent("""\
            name: Build and Release
            on:
              push:
            permissions:
              contents: write
            {concurrency}
            jobs:
              release:
                runs-on: ubuntu-latest
                steps: []
            """).format(concurrency=concurrency))

    def test_release_that_queues_every_run_passes(self):
        self.release("concurrency:\n  group: release\n  cancel-in-progress: false\n  queue: max")
        self.assertEqual(self.check().returncode, 0)

    def test_release_without_concurrency_fails(self):
        self.release("")
        self.assertIn("no concurrency group", self.check().stderr)

    def test_release_that_drops_pending_runs_fails(self):
        self.release("concurrency:\n  group: release\n  cancel-in-progress: false")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("concurrency.queue", result.stderr)

    def test_workflow_without_permissions_fails(self):
        self.workflow("lint.yml", """\
            name: Lint
            on: [push]
            jobs:
              lint:
                runs-on: ubuntu-latest
                steps: []
            """)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("states no permissions for lint", result.stderr)

    def test_permissions_on_every_job_pass(self):
        self.workflow("lint.yml", """\
            name: Lint
            on: [push]
            jobs:
              lint:
                runs-on: ubuntu-latest
                permissions:
                  contents: read
                steps: []
            """)
        self.assertEqual(self.check().returncode, 0)


class Coverage(Repository):
    def report(self, project, covered, total, branches=(1, 2)):
        self.write(f"coverage/{project}/abc/coverage.cobertura.xml", f"""\
            <coverage lines-covered="{covered}" lines-valid="{total}"
                      branches-covered="{branches[0]}" branches-valid="{branches[1]}"/>
            """)

    def coverage(self, *args):
        return run("coverage.py", "coverage", *args, cwd=self.root)

    def test_reports_without_a_floor(self):
        self.report("Example.Tests", 5, 10)
        result = self.coverage()
        self.assertEqual(result.returncode, 0)
        self.assertIn("| Example.Tests | 50.00% (5/10) | 50.00% (1/2) |", result.stdout)

    def test_every_line_means_every_line(self):
        self.report("Example.Tests", 99999, 100000)
        self.assertEqual(self.coverage("--minimum", "100").returncode, 1)
        self.report("Example.Tests", 100000, 100000)
        self.assertEqual(self.coverage("--minimum", "100").returncode, 0)

    def test_each_report_is_held_to_the_floor(self):
        self.report("Core.Tests", 80, 100)
        self.report("Database.Tests", 79, 100)
        result = self.coverage("--minimum", "80")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Database.Tests", result.stderr)
        self.assertNotIn("Core.Tests: line coverage", result.stderr)

    def test_no_reports_only_fail_with_a_floor(self):
        (self.root / "coverage").mkdir()
        self.assertEqual(self.coverage().returncode, 0)
        self.assertEqual(self.coverage("--minimum", "50").returncode, 1)

    def test_writes_the_job_summary(self):
        self.report("Example.Tests", 1, 1)
        summary = self.root / "summary.md"
        run("coverage.py", "coverage", cwd=self.root, env={"GITHUB_STEP_SUMMARY": str(summary)}, check=True)
        self.assertIn("## .NET coverage", summary.read_text())


class CheckGuid(Repository):
    def setUp(self):
        super().setUp()
        self.manifest()
        self.write("Plugin.cs", f'public override Guid Id => Guid.Parse("{GUID}");\n')
        self.write("Configuration/configPage.html", f"<script>var pluginId = '{GUID.upper()}';</script>\n")

    def check(self, guid_files="Plugin.cs Configuration/configPage.html", manifests="manifest.json",
              repository=REPOSITORY):
        return run("check-guid.sh", cwd=self.root,
                   env={"GUID_FILES": guid_files, "MANIFESTS": manifests, "REPOSITORY": repository})

    def test_one_guid_everywhere_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(GUID, result.stdout)

    def test_page_that_drifted_from_the_plugin_fails(self):
        self.write("Configuration/configPage.html", f"<script>var pluginId = '{OTHER_GUID}';</script>\n")
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not the same everywhere", result.stderr)

    def test_file_naming_two_guids_fails(self):
        self.write("Plugin.cs", f'"{GUID}" "{OTHER_GUID}"\n')
        self.assertIn("must name exactly one GUID", self.check().stderr)

    def test_directory_build_props_joins_in(self):
        self.write("Directory.Build.props", f"<Project><PropertyGroup><PluginGuid>{OTHER_GUID}</PluginGuid></PropertyGroup></Project>\n")
        self.assertEqual(self.check().returncode, 1)

    def test_manifest_without_an_entry_for_the_guid_fails(self):
        self.manifest(entries=[self.entry(guid=OTHER_GUID)])
        self.assertIn("has 0 entries", self.check().stderr)

    def test_manifest_may_keep_a_frozen_entry_under_another_guid(self):
        self.manifest(entries=[self.entry(), self.entry(guid=OTHER_GUID, name="Old name")])
        self.assertEqual(self.check().returncode, 0)

    def test_every_listed_manifest_is_checked(self):
        self.manifest("manifest-12.json", entries=[])
        self.assertEqual(self.check(manifests="manifest.json manifest-12.json").returncode, 1)

    def test_image_url_must_name_this_repository(self):
        self.manifest(entries=[self.entry(imageUrl="https://raw.githubusercontent.com/someone/else/main/icon.png")])
        self.assertIn("does not point at", self.check().stderr)

    def test_another_plugins_guid_fails(self):
        imdb = "f5a3c7e1-9b2d-4f6a-8e0c-1d3b5a7c9e2f"
        for path in ("Plugin.cs", "Configuration/configPage.html"):
            self.write(path, f"{imdb}\n")
        self.manifest(entries=[self.entry(guid=imdb)])
        self.assertIn("belongs to IMDb Ratings", self.check().stderr)
        self.assertEqual(self.check(repository="voc0der/jellyfin-plugin-imdb-ratings").returncode, 1,
                         "the imageUrl still names the example repository")

    def test_a_plugins_own_guid_is_not_a_collision(self):
        imdb = "f5a3c7e1-9b2d-4f6a-8e0c-1d3b5a7c9e2f"
        own = "voc0der/jellyfin-plugin-imdb-ratings"
        for path in ("Plugin.cs", "Configuration/configPage.html"):
            self.write(path, f"{imdb}\n")
        self.manifest(entries=[self.entry(guid=imdb, imageUrl=f"https://raw.githubusercontent.com/{own}/main/icon.png")])
        result = self.check(repository=own)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_template_guid_fails(self):
        template = "eb5d7894-8eef-4b36-aa6f-5d124e828ce1"
        for path in ("Plugin.cs", "Configuration/configPage.html"):
            self.write(path, f"{template}\n")
        self.manifest(entries=[self.entry(guid=template)])
        self.assertIn("Jellyfin plugin template", self.check().stderr)


class ReleaseVersion(Repository):
    def setUp(self):
        super().setUp()
        git("init", "-q", "-b", "main", cwd=self.root)
        self.commit("first")

    def commit(self, message):
        git("commit", "-q", "--allow-empty", "-m", message, cwd=self.root)

    def version(self, **env):
        result = run("release-version.sh", cwd=self.root,
                     env={"GITHUB_REPOSITORY": REPOSITORY, **env}, check=True)
        return dict(line.split("=", 1) for line in result.stdout.splitlines())

    def test_first_release(self):
        out = self.version()
        self.assertEqual(out["version"], "1.0.0.1")
        self.assertEqual(out["previous"], "")
        self.assertIn("- first", (self.root / "CHANGELOG.md").read_text())

    def test_bumps_the_latest_release(self):
        git("tag", "1.0.0.9", cwd=self.root)
        self.commit("feat: something")
        out = self.version()
        self.assertEqual((out["version"], out["tag"], out["previous"]), ("1.0.0.10", "1.0.0.10", "1.0.0.9"))
        changelog = (self.root / "CHANGELOG.md").read_text()
        self.assertIn("- feat: something", changelog)
        self.assertNotIn("- first", changelog)
        self.assertIn(f"compare/1.0.0.9...1.0.0.10", changelog)

    def test_tags_that_are_not_bare_versions_are_ignored(self):
        git("tag", "1.0.0.3", cwd=self.root)
        git("tag", "v4.0.0.4", cwd=self.root)
        git("tag", "1.0.0.9-rc1", cwd=self.root)
        self.assertEqual(self.version()["version"], "1.0.0.4")

    def test_raising_the_floor_starts_a_new_line(self):
        git("tag", "1.0.0.9", cwd=self.root)
        self.write("Directory.Build.props", "<Project><PropertyGroup><Version>1.1.0.0</Version></PropertyGroup></Project>\n")
        self.assertEqual(self.version()["version"], "1.1.0.1")

    def test_floor_from_the_root_project(self):
        self.write("Example.csproj", "<Project><PropertyGroup><Version>1.0.1.57</Version></PropertyGroup></Project>\n")
        out = self.version(FIRST_RELEASE_BASE="HEAD")
        self.assertEqual((out["version"], out["previous"]), ("1.0.1.58", "HEAD"))

    def test_a_tag_on_another_branch_does_not_count_but_is_not_reused(self):
        git("tag", "1.0.0.1", cwd=self.root)
        git("checkout", "-q", "-b", "elsewhere", cwd=self.root)
        self.commit("elsewhere")
        git("tag", "1.0.0.2", cwd=self.root)
        git("checkout", "-q", "main", cwd=self.root)
        result = run("release-version.sh", cwd=self.root)
        self.assertEqual(result.returncode, 1)
        self.assertIn("refusing to reuse", result.stderr)

    def test_changelog_path(self):
        self.version(CHANGELOG=str(self.root / "out.md"))
        self.assertTrue((self.root / "out.md").exists())
        self.assertFalse((self.root / "CHANGELOG.md").exists())


class Archive(Repository):
    def setUp(self):
        super().setUp()
        self.manifest()
        (self.root / "artifacts").mkdir()

    def archive(self, version="1.0.0.1", name="Example", folder=None, guid=GUID, path=None, meta=True):
        folder = folder or f"Example_{version}"
        path = path or self.root / "artifacts" / f"{folder}.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(f"{folder}/Jellyfin.Plugin.Example.dll", b"MZ")
            if meta:
                archive.writestr(f"{folder}/meta.json", json.dumps(
                    {"guid": guid, "name": name, "version": version, "targetAbi": "12.0.0.0"}))
        return path

    def check(self, version="1.0.0.1", **env):
        return run("check-archive.sh", version, cwd=self.root, env=env)

    def test_good_archive(self):
        self.archive()
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("name=Example_1.0.0.1", result.stdout)
        self.assertIn("abi=12.0.0.0", result.stdout)

    def test_version_must_be_this_builds(self):
        self.archive(version="1.0.0.0")
        self.assertIn("this build is 1.0.0.1", self.check().stderr)

    def test_name_must_match_the_catalogue(self):
        self.archive(name="Example Plugin")
        self.assertIn("side by side", self.check().stderr)

    def test_guid_must_be_in_the_catalogue(self):
        self.archive(guid=OTHER_GUID)
        self.assertIn("does not match exactly one entry", self.check().stderr)

    def test_one_archive_only(self):
        self.archive()
        self.archive(folder="Example_other")
        self.assertIn("exactly one archive", self.check().stderr)

    def test_meta_json_is_required(self):
        self.archive(meta=False)
        self.assertIn("no valid", self.check().stderr)


class UpdateManifests(Archive):
    def update(self, archive, version="1.0.0.2", tag="1.0.0.2", manifests="manifest.json"):
        self.write("CHANGELOG.md", "## What's Changed\n\n- a change\n")
        return run("update-manifests.sh", archive, version, tag, "CHANGELOG.md", cwd=self.root,
                   env={"MANIFESTS": manifests, "GITHUB_REPOSITORY": REPOSITORY})

    def read(self, path="manifest.json"):
        return json.loads((self.root / path).read_text())

    def test_adds_the_release_to_the_plugins_entry(self):
        old = {"version": "1.0.0.1", "targetAbi": "12.0.0.0"}
        frozen = self.entry(guid=OTHER_GUID, name="Frozen", versions=[old])
        self.manifest(entries=[frozen, self.entry(versions=[old])])
        archive = self.archive(version="1.0.0.2")
        result = self.update(archive)
        self.assertEqual(result.returncode, 0, result.stderr)

        frozen_after, entry = self.read()
        self.assertEqual(frozen_after, frozen)
        latest = entry["versions"][0]
        self.assertEqual(latest["version"], "1.0.0.2")
        self.assertEqual(latest["targetAbi"], "12.0.0.0")
        self.assertEqual(latest["sourceUrl"],
                         f"https://github.com/{REPOSITORY}/releases/download/1.0.0.2/Example_1.0.0.2.zip")
        self.assertEqual(latest["changelog"], "## What's Changed\n\n- a change\n")
        self.assertEqual(len(latest["checksum"]), 32)
        self.assertEqual(entry["versions"][1], old)

    def test_refuses_a_version_already_listed(self):
        self.manifest(entries=[self.entry(versions=[{"version": "1.0.0.2"}])])
        self.assertIn("already lists version", self.update(self.archive(version="1.0.0.2")).stderr)

    def test_later_catalogues_follow_the_first(self):
        self.manifest("manifest-12.json", entries=[self.entry(description="Current description.")])
        self.manifest("manifest.json", entries=[self.entry(description="Stale description.")])
        archive = self.archive(version="1.0.0.2")
        result = self.update(archive, manifests="manifest-12.json manifest.json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.read("manifest.json")[0]["description"], "Current description.")
        self.assertEqual(self.read("manifest.json")[0]["versions"][0]["version"], "1.0.0.2")

    def test_image_url_follows_the_icon(self):
        archive = self.archive(version="1.0.0.2")
        self.update(archive)
        self.assertNotIn("imageUrl", self.read()[0])
        self.write("icon.png", "png")
        self.manifest()
        self.update(archive)
        self.assertEqual(self.read()[0]["imageUrl"], f"https://raw.githubusercontent.com/{REPOSITORY}/main/icon.png")


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CheckPageScripts(Repository):
    def check(self, *files):
        return run("check-page-scripts.sh", *files, cwd=self.root)

    def test_scripts_and_modules_parse(self):
        self.write("a.js", "function a() { return 1; }\n")
        self.write("b.js", "export const b = 1;\n")
        self.assertEqual(self.check("a.js", "b.js").returncode, 0)

    def test_syntax_error_fails(self):
        self.write("a.js", "function a( {\n")
        result = self.check("a.js")
        self.assertEqual(result.returncode, 1)
        self.assertIn("does not parse", result.stderr)

    def test_inline_page_scripts_are_checked(self):
        self.write("page.html", """\
            <div>
            <script src="elsewhere.js"></script>
            <script type="text/template"><p>{{ not js }}</p></script>
            <script>
              var ok = true;
            </script>
            </div>
            """)
        result = self.check("page.html")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("script at line 4", result.stdout)

    def test_broken_inline_script_names_its_line(self):
        self.write("page.html", "<p>\n</p>\n<script>\nvar = ;\n</script>\n")
        result = self.check("page.html")
        self.assertEqual(result.returncode, 1)
        self.assertIn("script at line 3", result.stderr)

    def test_page_with_nothing_to_check_fails(self):
        self.write("page.html", '<script src="page.js"></script>\n')
        self.assertIn("no inline script", self.check("page.html").stderr)


if __name__ == "__main__":
    unittest.main()
