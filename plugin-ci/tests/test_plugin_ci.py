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


ANNOTATE = {"GITHUB_ACTIONS": "true"}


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

    def stub(self, name, script):
        """Puts a program of this name first on the PATH, and returns that PATH."""
        program = self.write(f"stubs/{name}", "#!/bin/sh\n" + textwrap.dedent(script))
        program.chmod(0o755)
        return f"{program.parent}{os.pathsep}{os.environ['PATH']}"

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

    def check(self, **env):
        return run("check-workflows.py", cwd=self.root, env=env)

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

    def test_a_repository_without_workflows_has_nothing_to_check(self):
        result = self.check()
        self.assertEqual(result.returncode, 0)
        self.assertIn("nothing to check", result.stdout)

    def test_every_way_of_writing_triggers_is_read(self):
        for name, on in (("One", "pull_request"), ("Several", "[push, pull_request]")):
            self.workflow(f"{name.lower()}.yml", f"name: {name}\non: {on}\npermissions: {{}}\njobs: {{}}\n")
        self.workflow("none.yml", "name: None\npermissions: {}\njobs: {}\n")
        self.renovate("Nothing")
        result = self.check()
        self.assertIn('"One" runs on pull requests', result.stderr)
        self.assertIn('"Several" runs on pull requests', result.stderr)
        self.assertNotIn('"None" runs on pull requests', result.stderr)

    def test_a_list_that_does_not_wake_renovate_is_left_alone(self):
        self.lint()
        self.workflow("after.yml", """\
            name: After
            on:
              workflow_run:
                workflows: Gone
                branches: main
            permissions: {}
            jobs: {}
            """)
        self.workflow("anywhere.yml", """\
            name: Anywhere
            on:
              workflow_run:
                workflows: [Gone]
            permissions: {}
            jobs: {}
            """)
        self.assertEqual(self.check().returncode, 0)

    def test_a_file_that_is_not_a_workflow_states_nothing(self):
        self.workflow("empty.yml", "")
        self.assertEqual(self.check().returncode, 0)

    def test_problems_are_annotated_on_the_workflow(self):
        self.release("")
        result = self.check(**ANNOTATE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error file=.github/workflows/release.yml::has no concurrency group", result.stdout)


class CheckRoutes(Repository):
    """The rules match ASP.NET Core's, which was asked for every plugin's routes to compare."""

    def check(self, *args, check=None, **env):
        return run("check-routes.py", *args, cwd=self.root, env=env, check=check)

    def routes(self, source, path="Api/ThingController.cs"):
        """What --write lists for a source file, as (who, method, path)."""
        self.write(path, source)
        self.check("--write", check=True)
        listed = self.root / ".github/routes.txt"
        if not listed.exists():
            return []
        return [tuple(line.split(None, 2)) for line in listed.read_text().splitlines() if line and line[0] != "#"]

    def unreadable(self, source):
        self.write("Api/ThingController.cs", source)
        result = self.check(check=False)
        return result.stderr

    CONTROLLER = """\
        using Microsoft.AspNetCore.Mvc;

        namespace Example.Api;

        [ApiController]
        [Authorize(Policy = Policies.RequiresElevation)]
        [Route("Plugins/Example")]
        public class ThingController : ControllerBase
        {
            [HttpGet("Status")]
            public ActionResult Status() => Ok();

            [HttpGet("Script")]
            [AllowAnonymous]
            public ActionResult Script() => Ok();
        }
        """

    def test_the_list_passes_until_the_code_differs(self):
        self.write("Api/ThingController.cs", self.CONTROLLER)
        self.assertIn("2 routes written", self.check("--write", check=True).stdout)
        self.assertIn("2 routes let in who", self.check(check=True).stdout)

        self.write("Api/ThingController.cs", self.CONTROLLER.replace("(Policy = Policies.RequiresElevation)", ""))
        result = self.check(check=False)
        self.assertIn("error: GET /Plugins/Example/Status lets in: user. The list says: admin.", result.stderr)
        self.assertIn("--write", result.stderr)
        self.assertNotIn("Script", result.stderr)

        self.write("Api/ThingController.cs", self.CONTROLLER.replace('"Status"', '"State"'))
        result = self.check(check=False, **ANNOTATE)
        self.assertIn("::error file=.github/routes.txt::GET /Plugins/Example/State is not listed. The code lets in: admin.", result.stdout)
        self.assertIn("GET /Plugins/Example/Status is listed, but no action answers it.", result.stdout)

    def test_routes_without_a_list_fail(self):
        self.write("Api/ThingController.cs", self.CONTROLLER)
        self.assertIn("is not listed", self.check(check=False).stderr)

    def test_a_plugin_without_routes_needs_no_list(self):
        self.write("Plugin.cs", "namespace Example;\npublic class Plugin { public void Run() { } }\n")
        self.assertIn("adds no routes", self.check(check=True).stdout)
        self.assertEqual([], self.routes("public class Other { }", "Other.cs"))

    def test_a_damaged_list_fails(self):
        self.write("Api/ThingController.cs", self.CONTROLLER)
        self.write(".github/routes.txt", "# comment\n\nadmin GET\n")
        self.assertIn(".github/routes.txt:3 is not a line of who, method and path", self.check(check=False).stderr)

    def test_wrong_arguments_are_refused(self):
        self.assertEqual(2, self.check("--wrong").returncode)

    def test_who_is_let_in(self):
        self.assertEqual(
            [
                ("anyone", "GET", "/T/Anonymous"),
                ("admin", "GET", "/T/ByName"),
                ("admin", "GET", "/T/ByPosition"),
                ("admin", "GET", "/T/Elevated"),
                ("Download+role:Editor,Owner", "GET", "/T/Named"),
                ("anyone", "GET", "/T/Nothing"),
                ("anyone", "GET", "/T/Opened"),
                ("user", "GET", "/T/SignedIn"),
            ],
            self.routes("""\
                [Route("T")]
                public class ThingController : ControllerBase
                {
                    [HttpGet("Nothing")] public void A() { }
                    [HttpGet("SignedIn"), Authorize] public void B() { }
                    [HttpGet("Elevated"), Microsoft.AspNetCore.Authorization.AuthorizeAttribute(Policy = MediaBrowser.Common.Api.Policies.RequiresElevation)] public void C() { }
                    [HttpGet("ByPosition"), Authorize("RequiresElevation")] public void D() { }
                    [HttpGet("ByName"), Authorize(policy: "RequiresElevation")] public void E() { }
                    [HttpGet("Named"), Authorize(Policy = "Download", Roles = "Editor, Owner", AuthenticationSchemes = "X")] public void F() { }
                    [HttpGet("Anonymous"), AllowAnonymous] public void G() { }
                    [HttpGet("Opened"), Authorize, AllowAnonymous] public void H() { }
                }
                """),
        )

    def test_how_an_action_gets_its_addresses(self):
        self.assertEqual(
            [
                ("anyone", "DELETE", "/Absolute"),
                ("anyone", "GET", "/Rooted/{id}"),
                ("anyone", "ANY", "/api/Thing"),
                ("anyone", "ANY", "/api/Thing/Anything"),
                ("anyone", "GET", "/api/Thing/Both"),
                ("anyone", "HEAD", "/api/Thing/Both"),
                ("anyone", "GET", "/api/Thing/Listed"),
                ("anyone", "POST", "/api/Thing/Listed"),
                ("anyone", "PUT", "/api/Thing/Named"),
                ("anyone", "PATCH", "/api/Thing/Together"),
                ("anyone", "OPTIONS", "/api/Thing/Token"),
            ],
            self.routes("""\
                [Route("api/[controller]/")]
                public class ThingController : ControllerBase
                {
                    public ThingController(int x) { }
                    public int Property { get; set; } = Make(1);
                    public Func<int> Field = Make(2);
                    public static void Helper() { }
                    private void Hidden() { }
                    [NonAction] public void NotServed() { }
                    public void Bare() { }
                    [Route("Anything")] public void A() { }
                    [HttpGet("Both"), HttpHead("Both")] public void B() { }
                    [AcceptVerbs("get", "POST", Route = "Listed")] public void C() { }
                    [HttpPut(template: "Named", Name = "x")] public void D() { }
                    [HttpPatch, Route("Together")] public void E() { }
                    [HttpOptions("[action]")] public void Token() { }
                    [HttpDelete("/Absolute")] public void F() { }
                    [HttpGet("~/Rooted/{id}")] public (int A, string B) G([FromRoute] int id) => (id, "}");
                }
                """),
        )

    def test_a_class_with_several_routes_serves_every_action_at_each(self):
        self.assertEqual(
            [("user", "GET", "/A/X"), ("user", "GET", "/B/X")],
            self.routes("""\
                [Authorize, Route("A"), Route(template: "B")]
                public class ThingController : ControllerBase { [HttpGet("X")] public Task<ActionResult<Dictionary<string, int>>> X() { return null; } }
                """),
        )

    def test_an_action_without_an_address_is_not_served(self):
        self.assertEqual(
            [],
            self.routes("public sealed class LimitController(IFactory factory) : IDisposable { public void Apply() { } public void Dispose() { } }"),
        )

    def test_base_classes_and_partial_classes_count(self):
        self.write("Api/Base.cs", """\
            [Authorize(Policy = Policies.RequiresElevation)]
            [Route("Base")]
            public abstract class Guarded<T> : ControllerBase where T : class
            {
                [HttpGet("Inherited")] public void Inherited() { }
            }
            """)
        self.write("Api/Part.cs", """\
            namespace Example
            {
                public partial class Things { [HttpGet("Part")] public void Part() { } }
            }
            """)
        self.assertEqual(
            [("admin", "GET", "/Base/Inherited"), ("admin", "GET", "/Base/Own"), ("admin", "GET", "/Base/Part")],
            self.routes("""\
                [ApiController]
                public partial class Things : Guarded<string>, IThing<int, int> { [HttpGet("Own")] public void Own() { } }
                public record struct Point(int X);
                public record class Named(string Name);
                """),
        )

    def test_two_actions_at_one_address_are_both_listed(self):
        self.assertEqual(
            [("admin,anyone", "GET", "/A")],
            self.routes("""\
                public class ThingController : ControllerBase
                {
                    [HttpGet("A"), Authorize(Policies.RequiresElevation)] public void One() { }
                    [HttpGet("A")] public void Two(int x) { }
                }
                """),
        )

    def test_what_looks_like_code_but_is_not_is_ignored(self):
        self.assertEqual(
            [("user", "GET", "/T/Real")],
            self.routes('''\
                #region [HttpGet("Region")]
                [assembly: AllowAnonymous]
                // [AllowAnonymous] public class {
                /* [HttpGet("Comment")] { */
                [Route("T")]
                public class ThingController : ControllerBase
                {
                    private const string A = "{ [HttpGet(\\"x\\")]", B = @"a ""quoted"" {", C = $"{1}", D = """{ "raw" { """;
                    private const char E = '{', F = '\\'';
                    [HttpGet("Real"), Authorize] [return: AllowAnonymous] public void Real() { var x = new { }; }
                }
                '''),
        )
        self.write("tests/Fake/FakeController.cs", self.CONTROLLER)
        self.write("Example.Tests/FakeController.cs", self.CONTROLLER)
        self.write(".cache/FakeController.cs", self.CONTROLLER)
        self.assertIn("1 routes let in", self.check(check=True).stdout)

    def test_what_cannot_be_read_is_an_error(self):
        controller = "public class ThingController : ControllerBase {{ {} public void A() {{ }} }}"
        for attribute, problem in {
            "[HttpGet(Routes.Status)]": "ThingController.A: its route, Routes.Status, is not a plain string",
            '[HttpGet("a" + "b")]': "is not a plain string",
            "[Route]": "is not a plain string",
            '[HttpGet("a"), Authorize(Policy = "a" + "b")]': "ThingController.A: cannot read a+b",
        }.items():
            with self.subTest(attribute):
                self.assertIn(problem, self.unreadable(controller.format(attribute)))
        self.assertIn("Api/ThingController.cs: a bracket is never closed", self.unreadable("public class ThingController {"))
        self.assertIn("adds a route with MapGet", self.unreadable('public class Startup { void A() { app.MapGet("/x", () => 1); } }'))


class Coverage(Repository):
    def report(self, project, covered, total, branches=(1, 2)):
        self.write(f"coverage/{project}/abc/coverage.cobertura.xml", f"""\
            <coverage lines-covered="{covered}" lines-valid="{total}"
                      branches-covered="{branches[0]}" branches-valid="{branches[1]}"/>
            """)

    def coverage(self, *args, **env):
        return run("coverage.py", "coverage", *args, cwd=self.root, env=env)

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

    def test_the_title_can_be_changed(self):
        self.report("shell", 1, 1)
        self.assertIn("## Coverage\n", self.coverage("--title", "Coverage").stdout)

    def test_a_floor_that_is_not_a_percentage_is_refused(self):
        self.report("Example.Tests", 1, 1)
        self.assertIn("not a number: 'most'", self.coverage("--minimum", "most").stderr)
        self.assertIn("not a percentage: 101", self.coverage("--minimum", "101").stderr)

    def test_a_report_that_makes_no_sense_fails(self):
        self.write("coverage/Broken.Tests/abc/coverage.cobertura.xml", "<coverage")
        self.report("Lines.Tests", 11, 10)
        self.report("Branches.Tests", 1, 1, branches=(3, 2))
        result = self.coverage()
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stderr.count("not a usable coverage report"), 3)
        self.assertIn("lines-covered is outside 0..lines-valid", result.stderr)
        self.assertIn("branches-covered is outside 0..branches-valid", result.stderr)

    def test_a_report_of_no_lines_does_not_meet_a_floor(self):
        self.report("Example.Tests", 0, 0)
        self.assertEqual(self.coverage().returncode, 0)
        self.assertIn("covers no lines at all", self.coverage("--minimum", "1").stderr)

    def test_failures_are_annotated(self):
        self.report("Example.Tests", 1, 2)
        result = self.coverage("--minimum", "99.5", **ANNOTATE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error::Example.Tests: line coverage 50.00% (1/2) is below the required 99.5%", result.stdout)


class CheckGuid(Repository):
    def setUp(self):
        super().setUp()
        self.manifest()
        self.write("Plugin.cs", f'public override Guid Id => Guid.Parse("{GUID}");\n')
        self.write("Configuration/configPage.html", f"<script>var pluginId = '{GUID.upper()}';</script>\n")

    def check(self, *args, guid_files="Plugin.cs Configuration/configPage.html", manifests="manifest.json",
              repository=REPOSITORY, **env):
        return run("check-guid.sh", *args, cwd=self.root,
                   env={"GUID_FILES": guid_files, "MANIFESTS": manifests, "REPOSITORY": repository, **env})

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

    def test_an_unknown_option_is_refused(self):
        result = self.check("--offline")
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    def test_a_listed_file_that_is_missing_fails(self):
        self.assertIn("Api/Client.js is listed in guid-files but does not exist",
                      self.check(guid_files="Plugin.cs Api/Client.js").stderr)

    def test_without_guid_files_the_catalogue_names_the_guid_and_says_what_went_unchecked(self):
        result = self.check(guid_files="")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(GUID, result.stdout)
        self.assertIn("warning: No guid-files are declared", result.stderr)
        self.assertIn("::warning::No guid-files are declared", self.check(guid_files="", **ANNOTATE).stdout)

    def test_a_catalogue_without_a_real_guid_fails(self):
        for guid in ("", "not-a-guid", "00000000-0000-0000-0000-000000000000"):
            self.manifest(entries=[self.entry(guid=guid)])
            result = self.check(guid_files="", **ANNOTATE)
            self.assertEqual(result.returncode, 1)
            self.assertIn(f"::error::No valid plugin GUID found (got '{guid}')", result.stdout)

    def test_a_catalogue_that_is_not_a_list_fails(self):
        self.write("manifest.json", "{}")
        self.assertIn("is not a JSON array", self.check().stderr)

    def test_a_catalogue_that_repeats_a_guid_fails(self):
        self.manifest(entries=[self.entry(), self.entry(guid=OTHER_GUID), self.entry(guid=OTHER_GUID.upper())])
        self.assertIn("lists the same GUID more than once", self.check().stderr)

    def test_the_repository_is_read_from_the_origin(self):
        unnamed = {"repository": "", "GITHUB_REPOSITORY": ""}
        git("init", "-q", cwd=self.root)
        self.assertIn("Cannot tell which repository", self.check(**unnamed).stderr)
        git("remote", "add", "origin", f"git@github.com:{REPOSITORY}.git", cwd=self.root)
        result = self.check(**unnamed)
        self.assertEqual(result.returncode, 0, result.stderr)
        git("remote", "set-url", "origin", "https://github.com/someone/else.git", cwd=self.root)
        self.assertIn("does not point at someone/else", self.check(**unnamed).stderr)
        git("remote", "set-url", "origin", "https://git.example.org/a/b.git", cwd=self.root)
        self.assertEqual(self.check(**unnamed).returncode, 2)

    def check_remote(self, *published):
        """Checks against other catalogues, the last of which publishes these entries."""
        self.write("published.json", json.dumps(published))
        path = self.stub("curl", f"""\
            for url; do :; done
            case "$url" in
              *9p4*) cat "{self.root}/published.json" ;;
              *K3ntas*) exit 22 ;;
              *) echo "[]" ;;
            esac
            """)
        return self.check("--remote", PATH=path)

    def test_a_guid_another_catalogue_publishes_fails(self):
        theirs = self.entry(imageUrl="https://raw.githubusercontent.com/someone/else/main/icon.png")
        result = self.check_remote(theirs)
        self.assertEqual(result.returncode, 1)
        self.assertIn("already published by another plugin in https://raw.githubusercontent.com/9p4/", result.stderr)

    def test_this_plugins_own_entry_in_another_catalogue_is_not_a_collision(self):
        result = self.check_remote(self.entry(), self.entry(guid=OTHER_GUID, imageUrl=None))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_catalogue_that_cannot_be_reached_is_reported_not_fatal(self):
        result = self.check_remote()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Could not fetch https://raw.githubusercontent.com/K3ntas/", result.stderr)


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

    def archive(self, version="1.0.0.1", name="Example", folder=None, guid=GUID, path=None, meta=True,
                abi="12.0.0.0", files=("Jellyfin.Plugin.Example.dll",)):
        folder = folder or f"Example_{version}"
        path = path or self.root / "artifacts" / f"{folder}.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for file in files:
                archive.writestr(f"{folder}/{file}", b"MZ")
            if meta:
                archive.writestr(f"{folder}/meta.json", json.dumps(
                    {"guid": guid, "name": name, "version": version, "targetAbi": abi}))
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

    def test_a_version_is_required(self):
        result = run("check-archive.sh", cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    def test_one_top_level_folder_only(self):
        path = self.archive()
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr("elsewhere/readme.txt", "")
        self.assertIn("must hold a single top-level folder", self.check().stderr)

    def test_an_assembly_is_required(self):
        self.archive(files=["readme.txt"])
        self.assertIn("has no assembly in Example_1.0.0.1/", self.check().stderr)

    def test_target_abi_must_have_four_parts(self):
        self.archive(abi="12.0")
        self.assertIn("targetAbi '12.0' is not a four-part version", self.check().stderr)

    def test_problems_are_annotated(self):
        self.assertIn("::error::build.sh must leave exactly one archive", self.check(**ANNOTATE).stdout)


class UpdateManifests(Archive):
    def update(self, archive, version="1.0.0.2", tag="1.0.0.2", manifests="manifest.json", **env):
        self.write("CHANGELOG.md", "## What's Changed\n\n- a change\n")
        return run("update-manifests.sh", archive, version, tag, "CHANGELOG.md", cwd=self.root,
                   env={"MANIFESTS": manifests, "GITHUB_REPOSITORY": REPOSITORY, **env})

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

    def test_all_four_arguments_are_required(self):
        result = run("update-manifests.sh", "Example.zip", cwd=self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    def test_a_catalogue_that_comes_out_wrong_is_not_replaced(self):
        self.manifest(entries=[self.entry(), self.entry(name="Same GUID again")])
        before = self.read()
        result = self.update(self.archive(version="1.0.0.2"), **ANNOTATE)
        self.assertEqual(result.returncode, 1)
        self.assertIn("::error::manifest.json did not come out leading with 1.0.0.2", result.stdout)
        self.assertEqual(self.read(), before)
        self.assertFalse((self.root / "manifest.json.tmp").exists())


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CheckPageScripts(Repository):
    def check(self, *files, **env):
        return run("check-page-scripts.sh", *files, cwd=self.root, env=env)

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

    def test_a_module_script_is_only_checked_as_a_module(self):
        self.write("page.html", """\
            <script type="module">
              import { b } from "./b.js";
              await b();
            </script>
            """)
        result = self.check("page.html")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok  page.html (script at line 1) (module)", result.stdout)

        self.write("page.html", '<script type="module">\nvar = ;\n</script>\n')
        result = self.check("page.html")
        self.assertEqual(result.returncode, 1)
        self.assertIn("As a module:", result.stderr)
        self.assertNotIn("As a script:", result.stderr)

    def test_files_to_check_are_required(self):
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)

    def test_a_file_that_cannot_be_checked_fails(self):
        self.write("page.css", "p { color: red }\n")
        result = self.check("page.css", "gone.js")
        self.assertEqual(result.returncode, 1)
        self.assertIn("page.css: is neither JavaScript nor HTML", result.stderr)
        self.assertIn("gone.js: is listed in page-scripts but does not exist", result.stderr)
        self.assertIn("::error file=gone.js::is listed in page-scripts", self.check("gone.js", **ANNOTATE).stdout)


if __name__ == "__main__":
    unittest.main()
