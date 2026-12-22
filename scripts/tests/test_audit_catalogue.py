"""Tests for scripts/audit-catalogue.sh.

The audit runs against a stand-in GitHub: a local HTTP server answers the contents API, a
bare repository on disk stands in for the plugin's, and each archive is put in the audit's
download cache ahead of time, so nothing here touches the network.

    python3 -m unittest discover -s scripts/tests
"""

import hashlib
import http.server
import json
import os
import pathlib
import pty
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "audit-catalogue.sh"
REPO = "example/jellyfin-plugin-example"
GUID = "11111111-2222-4333-8444-555555555555"


def git(*args, cwd):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True,
                          capture_output=True, text=True).stdout.strip()


class Api(http.server.BaseHTTPRequestHandler):
    """Answers the two contents-API calls the audit makes."""

    catalogues = {}
    authorizations = set()

    def do_GET(self):
        self.authorizations.add(self.headers.get("Authorization"))
        path = urllib.parse.urlparse(self.path).path
        prefix = f"/repos/{REPO}/contents"
        if path == prefix:
            body = json.dumps([{"type": "file", "name": name} for name in self.catalogues])
        elif path.startswith(prefix + "/") and self.catalogues.get(path[len(prefix) + 1:]):
            body = self.catalogues[path[len(prefix) + 1:]]
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, *args):
        pass


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Api)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        self.root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.cache = self.root / "cache"
        Api.catalogues = {}
        Api.authorizations = set()

        # The plugin's history: the commit a release is built from, a catalogue-only commit
        # on top of it, and a code change after that.
        work = self.root / "work"
        work.mkdir()
        git("init", "-q", "-b", "main", cwd=work)
        (work / "Plugin.cs").write_text("class Plugin {}\n")
        (work / "manifest.json").write_text("[]\n")
        git("add", ".", cwd=work)
        git("commit", "-q", "-m", "code", cwd=work)
        self.built = git("rev-parse", "HEAD", cwd=work)
        git("tag", "1.0.0.1", cwd=work)

        (work / "manifest.json").write_text('[{"versions": []}]\n')
        git("commit", "-q", "-am", "catalogue", cwd=work)
        git("tag", "1.0.0.2", cwd=work)

        (work / "Plugin.cs").write_text("class Plugin { int changed; }\n")
        git("commit", "-q", "-am", "more code", cwd=work)
        git("tag", "1.0.0.3", cwd=work)

        bare = self.root / "git" / f"{REPO}.git"
        bare.parent.mkdir(parents=True)
        git("clone", "-q", "--bare", str(work), str(bare), cwd=self.root)

        self.sources = self.root / "sources.txt"
        self.sources.write_text(f"https://raw.githubusercontent.com/{REPO}/main/manifest.json\n")

    def archive(self, version, *, tag=None, commit=None, meta=None, extra=(), stamp=True, repo=REPO,
                files=None):
        """Builds a release archive, puts it in the audit's cache, and returns its entry.

        files replaces everything in it: a name in the archive to what it holds.
        """
        tag = tag or version
        commit = commit or self.built
        folder = f"Example_{version}"
        url = f"https://github.com/{repo}/releases/download/{tag}/{folder}.zip"
        cached = self.cache / "archives" / (hashlib.md5(url.encode()).hexdigest()[:16] + ".zip")
        cached.parent.mkdir(parents=True, exist_ok=True)

        # An informational-version stamp as the compiler lays it out: a length byte, then
        # "<version>+<commit>".
        stamped = f"1{version}+{commit}" if stamp else version
        metadata = {"guid": GUID, "name": "Example", "version": version, "targetAbi": "12.0.0.0"}
        metadata.update(meta or {})
        if files is None:
            files = {
                f"{folder}/Jellyfin.Plugin.Example.dll": b"MZ\x00" + stamped.encode() + b"\x00",
                f"{folder}/meta.json": json.dumps(metadata),
                **{f"{folder}/{name}": b"MZ" for name in extra},
            }
        with zipfile.ZipFile(cached, "w") as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        return {
            "version": version,
            "targetAbi": "12.0.0.0",
            "sourceUrl": url,
            "checksum": hashlib.md5(cached.read_bytes()).hexdigest(),
        }

    def catalogue(self, *versions, name="manifest.json"):
        Api.catalogues[name] = json.dumps([{"guid": GUID, "name": "Example", "versions": list(versions)}])

    def audit(self, *args, stdout=subprocess.PIPE, **env):
        env = {
            **{name: value for name, value in os.environ.items() if name != "GITHUB_TOKEN"},
            "AUDIT_CACHE": str(self.cache),
            "AUDIT_GIT_BASE": f"file://{self.root / 'git'}",
            "GITHUB_API_URL": f"http://127.0.0.1:{self.server.server_address[1]}",
            **env,
        }
        return subprocess.run([str(SCRIPT), *args, str(self.sources)], env=env,
                              stdout=stdout, stderr=subprocess.PIPE, text=True)

    def assertUnverified(self, text, **env):
        """The audit fails on what it cannot trace, unless told to report it instead."""
        self.assertFailsWith(self.audit(**env), text)
        result = self.audit("--allow-unverified-provenance", **env)
        self.assertPasses(result)
        self.assertIn(f"? {text}", result.stdout)
        self.assertIn("1 of them were not traced to a commit", result.stdout)

    def assertPasses(self, result):
        self.assertEqual(result.returncode, 0, (result.stdout or "") + result.stderr)

    def assertFailsWith(self, result, text):
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(text, result.stdout)

    def test_archive_built_from_its_tag(self):
        self.catalogue(self.archive("1.0.0.1"))
        result = self.audit()
        self.assertPasses(result)
        self.assertIn("built from the commit tag 1.0.0.1 points at", result.stdout)
        self.assertIn("1 advertised entries match", result.stdout)

    def test_tag_ahead_by_a_catalogue_commit_is_the_same_code(self):
        self.catalogue(self.archive("1.0.0.2"))
        result = self.audit()
        self.assertPasses(result)
        self.assertIn("only by catalogue commits", result.stdout)

    def test_tag_ahead_by_code_is_other_code(self):
        self.catalogue(self.archive("1.0.0.3"))
        self.assertFailsWith(self.audit(), "the difference is more than the catalogue")

    def test_v_prefixed_tag_is_read_from_the_url(self):
        self.catalogue(self.archive("1.0.0.1", tag="v1.0.0.1"))
        work_tags = self.root / "git" / f"{REPO}.git"
        git("tag", "v1.0.0.1", self.built, cwd=work_tags)
        self.assertPasses(self.audit())

    def test_checksum_mismatch(self):
        entry = self.archive("1.0.0.1")
        entry["checksum"] = "0" * 32
        self.catalogue(entry)
        self.assertFailsWith(self.audit(), "checksum mismatch")

    def test_server_assembly_in_the_archive(self):
        self.catalogue(self.archive("1.0.0.1", extra=["MediaBrowser.Controller.dll"]))
        self.assertFailsWith(self.audit(), "ships the server's own assemblies")

    def test_plugin_dependency_is_not_a_server_assembly(self):
        self.catalogue(self.archive("1.0.0.1", extra=["Duende.IdentityModel.dll"]))
        self.assertPasses(self.audit())

    def test_meta_json_disagreeing_with_the_entry(self):
        self.catalogue(self.archive("1.0.0.1", meta={"targetAbi": "11.0.0.0"}))
        self.assertFailsWith(self.audit(), "meta.json says targetAbi '11.0.0.0'")

    def test_assembly_stamped_with_another_version(self):
        entry = self.archive("1.0.0.1")
        entry["version"] = "1.0.0.11"
        self.catalogue(entry)
        self.assertFailsWith(self.audit(), "does not identify itself as 1.0.0.11")

    def test_unstamped_assembly_fails_unless_allowed_and_is_counted(self):
        self.catalogue(self.archive("1.0.0.1", stamp=False))
        self.assertFailsWith(self.audit(), "carries no source-revision stamp")
        result = self.audit("--allow-unverified-provenance")
        self.assertPasses(result)
        self.assertIn("1 of them were not traced to a commit", result.stdout)

    def test_every_catalogue_file_is_audited(self):
        self.catalogue(self.archive("1.0.0.1"))
        broken = self.archive("1.0.0.2")
        broken["checksum"] = "0" * 32
        self.catalogue(broken, name="manifest-older.json")
        self.assertFailsWith(self.audit(), "manifest-older.json 1.0.0.2: checksum mismatch")

    def test_an_archive_that_cannot_be_fetched(self):
        entry = self.archive("1.0.0.1")
        entry["sourceUrl"] = f"http://127.0.0.1:{self.server.server_address[1]}/gone.zip"
        self.catalogue(entry)
        self.assertFailsWith(self.audit(), "the published sourceUrl could not be fetched")

    def test_an_archive_that_is_not_one_folder(self):
        for files in ({"Jellyfin.Plugin.Example.dll": b"MZ"}, {"One/a.dll": b"MZ", "Two/b.dll": b"MZ"}):
            self.catalogue(self.archive("1.0.0.1", files=files))
            self.assertFailsWith(self.audit(), "the archive is not one top-level folder")

    def test_an_archive_without_the_plugin(self):
        self.catalogue(self.archive("1.0.0.1", files={"Example/Other.dll": b"MZ"}))
        self.assertFailsWith(self.audit(), "the archive holds no Jellyfin.Plugin.*.dll")

    def test_an_archive_without_meta_json(self):
        dll = b"MZ\x001.0.0.1+" + self.built.encode() + b"\x00"
        self.catalogue(self.archive("1.0.0.1", files={"Example/Jellyfin.Plugin.Example.dll": dll}))
        result = self.audit()
        self.assertPasses(result)
        self.assertIn("no meta.json in this archive", result.stdout)

    def test_assemblies_built_from_different_commits(self):
        self.catalogue(self.archive("1.0.0.1", files={
            f"Example/Jellyfin.Plugin.{name}.dll": b"MZ\x001.0.0.1+" + commit.encode() + b"\x00"
            for name, commit in (("A", self.built), ("B", "b" * 40))}))
        self.assertFailsWith(self.audit(), "assemblies were built from different commits")

    def test_an_archive_released_by_another_repository(self):
        self.catalogue(self.archive("1.0.0.1", repo="someone/else"))
        self.assertFailsWith(self.audit(), f"the sourceUrl is not a release of {REPO}")

    def test_a_plugin_that_cannot_be_cloned(self):
        self.catalogue(self.archive("1.0.0.1"))
        self.assertUnverified(f"{REPO} could not be cloned", AUDIT_GIT_BASE=f"file://{self.root}/gone")

    def test_a_tag_that_does_not_exist(self):
        self.catalogue(self.archive("1.0.0.9"))
        self.assertUnverified("release tag 1.0.0.9 could not be resolved")

    def test_a_tag_made_after_the_cached_clone(self):
        self.catalogue(self.archive("1.0.0.1"))
        self.assertPasses(self.audit())
        git("tag", "1.0.0.4", self.built, cwd=self.root / "git" / f"{REPO}.git")
        self.catalogue(self.archive("1.0.0.4"))
        self.assertPasses(self.audit())

    def test_a_build_whose_commit_is_gone(self):
        self.catalogue(self.archive("1.0.0.1", commit="c" * 40))
        self.assertUnverified("the archive was built from cccccccccccc, which could not be obtained")

    def test_a_source_that_is_not_on_github(self):
        self.sources.write_text("https://example.org/manifest.json  # somewhere else\n")
        self.assertFailsWith(self.audit(), "not a raw.githubusercontent.com source: https://example.org/manifest.json")

    def test_a_repository_whose_catalogues_cannot_be_listed(self):
        self.sources.write_text("\nhttps://raw.githubusercontent.com/example/gone/main/manifest.json\n")
        self.assertFailsWith(self.audit(), "could not list example/gone's catalogue files")

    def test_a_catalogue_that_cannot_be_fetched(self):
        Api.catalogues["manifest.json"] = None
        self.assertFailsWith(self.audit(), f"could not fetch {REPO}/manifest.json")

    def test_the_token_is_sent_to_the_api_when_there_is_one(self):
        self.catalogue(self.archive("1.0.0.1"))
        self.assertPasses(self.audit())
        self.assertEqual(Api.authorizations, {None})
        Api.authorizations.clear()
        self.assertPasses(self.audit(GITHUB_TOKEN="a-token"))
        self.assertEqual(Api.authorizations, {"Bearer a-token"})

    def test_mistaken_arguments_are_refused(self):
        result = self.audit("--fast")
        self.assertEqual(result.returncode, 2)
        self.assertIn("unknown option: --fast", result.stderr)
        self.sources.unlink()
        result = self.audit()
        self.assertEqual(result.returncode, 2)
        self.assertIn("no such sources list", result.stderr)

    def test_a_terminal_gets_colours(self):
        self.catalogue(self.archive("1.0.0.1"))
        self.assertNotIn("\033[", self.audit().stdout)
        terminal, stdout = pty.openpty()
        self.addCleanup(os.close, terminal)
        with os.fdopen(stdout, "w") as stdout:
            self.assertPasses(self.audit(stdout=stdout))
            self.assertIn(b"\033[32m", os.read(terminal, 65536))


if __name__ == "__main__":
    unittest.main()
