"""Tests for the scripts that build and publish the catalogue, and capture the screenshots.

Sources are file:// URLs and the origin is a bare repository on disk, so nothing here
touches the network. A program standing in for a real one is put first on the PATH.

    python3 -m unittest discover -s scripts/tests
"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import textwrap
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parents[1]
README = "# Plugins\n\n<!-- BEGIN PLUGIN TABLE -->\nstale\n<!-- END PLUGIN TABLE -->\n\nAfter.\n"
RAW = "https://raw.githubusercontent.com/example/jellyfin-plugin-one/main/manifest.json"


def plugin(name, guid, repo, **extra):
    return {
        "guid": guid,
        "name": name,
        "overview": f"What {name} does.",
        "imageUrl": f"https://raw.githubusercontent.com/{repo}/main/icon.png",
        "versions": [{
            "version": "1.0.0.2",
            "targetAbi": "12.0.0.0",
            "sourceUrl": f"https://github.com/{repo}/releases/download/v1.0.0.2/one.zip",
        }],
        **extra,
    }


ONE = plugin("One", "11111111-1111-1111-1111-111111111111", "example/jellyfin-plugin-one")
TWO = plugin("two", "22222222-2222-2222-2222-222222222222", "example/jellyfin-plugin-two")


class Scripts(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.stubs = self.root / "stubs"
        self.stubs.mkdir()
        self.env = {
            **{name: value for name, value in os.environ.items()
               if name not in ("GITHUB_TOKEN", "PUBLISH_BRANCH", "PUBLISH_ATTEMPTS")},
            "PATH": f"{self.stubs}{os.pathsep}{os.environ['PATH']}",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
        }

    def write(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content if isinstance(content, str) else json.dumps(content))
        return target

    def stub(self, name, script="exit 0"):
        """A program that notes how it was called, then does this."""
        path = self.stubs / name
        path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.root}/calls"\n{textwrap.dedent(script)}\n')
        path.chmod(0o755)

    def calls(self):
        calls = self.root / "calls"
        return calls.read_text().splitlines() if calls.exists() else []

    def run_script(self, script, *args, cwd=None, **env):
        return subprocess.run([str(script if isinstance(script, pathlib.Path) else SCRIPTS / script), *map(str, args)],
                              cwd=cwd or self.root, env={**self.env, **env}, capture_output=True, text=True)

    def git(self, *args, cwd):
        return subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True,
                              capture_output=True, text=True).stdout.strip()

    def assertRefuses(self, result, text, status=1):
        self.assertEqual(result.returncode, status, result.stdout + result.stderr)
        self.assertIn(text, result.stderr)


class BuildManifest(Scripts):
    def build(self, *manifests, sources=None, **env):
        if sources is None:
            sources = "\n".join(self.write(f"source{i}.json", m).as_uri() for i, m in enumerate(manifests))
        return self.run_script("build-manifest.sh", self.write("sources.txt", sources), self.root / "out.json", **env)

    def built(self):
        return json.loads((self.root / "out.json").read_text())

    def test_joins_every_source_sorted_by_name(self):
        result = self.build([TWO], [ONE])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.built(), [ONE, TWO])
        self.assertIn("from 2 source manifests", result.stdout)

    def test_comments_blank_lines_and_windows_line_ends_are_fine(self):
        uri = self.write("one.json", [ONE]).as_uri()
        result = self.build(sources=f"# the plugins\r\n\r\n{uri}\r\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.built(), [ONE])

    def test_a_source_that_is_not_a_catalogue_is_refused(self):
        for manifest in ([], {}, [{"name": "No GUID"}], [{**ONE, "name": " "}]):
            self.assertRefuses(self.build([ONE], manifest), "invalid Jellyfin manifest")
            self.assertFalse((self.root / "out.json").exists())

    def test_two_plugins_with_one_guid_are_refused(self):
        self.assertRefuses(self.build([ONE], [{**TWO, "guid": ONE["guid"].upper()}]), "duplicate plugin GUIDs found")
        self.assertFalse((self.root / "out.json").exists())

    def test_sources_are_required(self):
        self.assertRefuses(self.build(sources="# none yet\n"), "contains no manifest URLs")
        self.assertRefuses(self.run_script("build-manifest.sh", "gone.txt", "out.json"), "does not exist: gone.txt")
        self.assertRefuses(self.run_script("build-manifest.sh"), "usage:", 2)

    # raw.githubusercontent.com can serve a copy from before the release that asked for this
    # build. The contents API cannot, but needs a token.
    def curl(self, contents_api):
        api = self.write("api.json", contents_api)
        raw = self.write("raw.json", [TWO])
        self.stub("curl", f"""\
            while [ $# -gt 1 ]; do
              [ "$1" = --output ] && output=$2
              shift
            done
            case "$1" in
              https://api.github.com/*) cp "{api}" "$output" ;;
              *) cp "{raw}" "$output" ;;
            esac""")

    def test_a_token_reads_the_source_through_the_contents_api(self):
        self.curl([ONE])
        self.assertEqual(self.build(sources=RAW, GITHUB_TOKEN="a-token").returncode, 0)
        self.assertEqual(self.built(), [ONE])
        call, = self.calls()
        self.assertIn("Authorization: Bearer a-token", call)
        self.assertTrue(call.endswith(
            "https://api.github.com/repos/example/jellyfin-plugin-one/contents/manifest.json?ref=main"), call)

    def test_without_a_token_the_source_is_read_directly(self):
        self.curl([ONE])
        self.assertEqual(self.build(sources=RAW).returncode, 0)
        self.assertEqual(self.built(), [TWO])
        self.assertEqual(len(self.calls()), 1)

    def test_a_contents_api_reply_that_is_not_json_falls_back(self):
        self.curl("<html>rate limited</html>")
        result = self.build(sources=RAW, GITHUB_TOKEN="a-token")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("falling back to raw", result.stderr)
        self.assertEqual(self.built(), [TWO])


class BuildReadme(Scripts):
    def build(self, manifest, *repos, readme=README):
        sources = "# plugins\n" + "".join(f"https://raw.githubusercontent.com/{repo}/main/manifest.json\n" for repo in repos)
        self.write("README.md", readme)
        return self.run_script("build-readme.sh", self.write("sources.txt", sources),
                               self.write("manifest.json", manifest), "README.md")

    def readme(self):
        return (self.root / "README.md").read_text()

    def test_replaces_only_the_table(self):
        result = self.build([ONE, TWO], "example/jellyfin-plugin-two", "example/jellyfin-plugin-one")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertIn("(2 plugins)", result.stdout)
        icon = '<img src="https://raw.githubusercontent.com/example/jellyfin-plugin-{0}/main/icon.png" alt="" width="20" align="top">'
        row = ("| " + icon + " [{1}](https://github.com/example/jellyfin-plugin-{0}) | What {1} does. | "
               "[1.0.0.2](https://github.com/example/jellyfin-plugin-{0}/releases/tag/v1.0.0.2) | 12+ |\n")
        self.assertEqual(self.readme(), (
            "# Plugins\n\n<!-- BEGIN PLUGIN TABLE -->\n\n"
            "| Plugin | What it does | Latest | Jellyfin |\n| --- | --- | --- | --- |\n"
            + row.format("one", "One") + row.format("two", "two")
            + "\n<!-- END PLUGIN TABLE -->\n\nAfter.\n"))

    def test_a_description_cannot_break_the_table(self):
        entry = {**ONE, "overview": None, "description": "Reads a|b\nand  more. "}
        self.assertEqual(self.build([entry], "example/jellyfin-plugin-one").returncode, 0)
        self.assertIn("| Reads a\\|b and more. |", self.readme())

    def test_a_source_without_plugins_keeps_a_row_and_is_reported(self):
        result = self.build([ONE], "example/jellyfin-plugin-one", "example/jellyfin-plugin-gone")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("warning: some sources contributed no plugins", result.stderr)
        self.assertIn("| [jellyfin-plugin-gone](https://github.com/example/jellyfin-plugin-gone) | — | — | — |", self.readme())

    def test_the_markers_must_each_appear_once(self):
        for readme in ("# Plugins\n", README + "<!-- END PLUGIN TABLE -->\n"):
            self.assertRefuses(self.build([ONE], "example/jellyfin-plugin-one", readme=readme), "expected exactly one")
            self.assertEqual(self.readme(), readme)

    def test_every_file_is_required(self):
        self.assertRefuses(self.run_script("build-readme.sh"), "usage:", 2)
        self.assertRefuses(self.run_script("build-readme.sh", "sources.txt", "manifest.json", "README.md"),
                           "file does not exist: sources.txt")


class PublishCatalogue(Scripts):
    def setUp(self):
        super().setUp()
        self.stub("sleep")
        self.source = self.write("one.json", [ONE])
        self.origin = self.root / "origin.git"
        self.git("init", "-q", "--bare", "-b", "main", str(self.origin), cwd=self.root)
        self.checkout = self.clone("checkout")
        (self.checkout / "sources.txt").write_text(self.source.as_uri() + "\n")
        (self.checkout / "manifest.json").write_text("[]\n")
        (self.checkout / "README.md").write_text(README)
        self.commit(self.checkout, "first")

    def clone(self, name):
        self.git("clone", "-q", str(self.origin), name, cwd=self.root)
        self.git("checkout", "-q", "-B", "main", cwd=self.root / name)
        return self.root / name

    def commit(self, checkout, message):
        self.git("add", ".", cwd=checkout)
        self.git("commit", "-q", "-m", message, cwd=checkout)
        self.git("push", "-q", "origin", "main", cwd=checkout)

    def publish(self, **env):
        return self.run_script("publish-catalogue.sh", "sources.txt", "manifest.json", "README.md",
                               cwd=self.checkout, **env)

    def published(self, path="manifest.json"):
        return self.git("show", f"main:{path}", cwd=self.origin)

    def log(self):
        return self.git("log", "--format=%s", "main", cwd=self.origin).splitlines()

    def test_publishes_the_catalogue_and_then_has_nothing_to_do(self):
        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("on attempt 1 of 5", result.stdout)
        self.assertEqual(json.loads(self.published()), [ONE])
        self.assertNotIn("stale", self.published("README.md"))
        self.assertEqual(self.log(), ["chore: update plugin catalogue [skip ci]", "first"])

        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("No catalogue changes", result.stdout)
        self.assertEqual(len(self.log()), 2)

    def test_a_commit_that_got_there_first_is_built_upon(self):
        other = self.clone("other")
        two = self.write("two.json", [TWO])
        (other / "sources.txt").write_text(f"{self.source.as_uri()}\n{two.as_uri()}\n")
        self.commit(other, "add two")

        result = self.publish()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("push rejected, resyncing with origin/main (attempt 1 of 5)", result.stderr)
        self.assertIn("on attempt 2 of 5", result.stdout)
        self.assertEqual(json.loads(self.published()), [ONE, TWO])
        self.assertEqual(self.log(), ["chore: update plugin catalogue [skip ci]", "add two", "first"])
        self.assertEqual(self.calls(), ["sleep 5"])

    def test_gives_up_when_every_push_is_rejected(self):
        hook = self.origin / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        self.assertRefuses(self.publish(PUBLISH_ATTEMPTS="2"), "could not publish the catalogue after 2 attempts")
        self.assertEqual(self.log(), ["first"])
        self.assertEqual(self.calls(), ["sleep 5"])

    def test_every_file_is_required(self):
        self.assertRefuses(self.run_script("publish-catalogue.sh"), "usage:", 2)


class CaptureScreenshots(Scripts):
    """Run from a copy of the layout, so a real screenshots/node_modules is neither used nor made."""

    def setUp(self):
        super().setUp()
        self.screenshots = self.root / "screenshots"
        self.screenshots.mkdir()
        (self.root / "scripts").mkdir()
        self.script = self.root / "scripts" / "capture-screenshots.sh"
        self.script.symlink_to(SCRIPTS / "capture-screenshots.sh")
        for program in ("docker", "npm", "npx"):
            self.stub(program)
        self.stub("node", "pwd")

    def test_installs_once_and_passes_its_arguments_on(self):
        result = self.run_script(self.script, "--only=seerr-proxy", "--keep")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], str(self.screenshots.resolve()))
        self.assertEqual(self.calls(), [
            "docker info", "npm install --silent", "npx playwright install chromium",
            "node capture.mjs --only=seerr-proxy --keep"])

        (self.root / "calls").unlink()
        (self.screenshots / "node_modules").mkdir()
        self.assertEqual(self.run_script(self.script).returncode, 0)
        self.assertEqual(self.calls(), ["docker info", "node capture.mjs"])

    def test_needs_docker(self):
        self.stub("docker", "exit 1")
        self.assertRefuses(self.run_script(self.script), "docker is not available")
        self.assertEqual(self.calls(), ["docker info"])


if __name__ == "__main__":
    unittest.main()
