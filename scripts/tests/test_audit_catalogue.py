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

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        prefix = f"/repos/{REPO}/contents"
        if path == prefix:
            body = json.dumps([{"type": "file", "name": name} for name in self.catalogues])
        elif path.startswith(prefix + "/") and path[len(prefix) + 1:] in self.catalogues:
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

    def archive(self, version, *, tag=None, commit=None, meta=None, extra=(), stamp=True):
        """Builds a release archive, puts it in the audit's cache, and returns its entry."""
        tag = tag or version
        commit = commit or self.built
        folder = f"Example_{version}"
        url = f"https://github.com/{REPO}/releases/download/{tag}/{folder}.zip"
        cached = self.cache / "archives" / (hashlib.md5(url.encode()).hexdigest()[:16] + ".zip")
        cached.parent.mkdir(parents=True, exist_ok=True)

        # An informational-version stamp as the compiler lays it out: a length byte, then
        # "<version>+<commit>".
        stamped = f"1{version}+{commit}" if stamp else version
        with zipfile.ZipFile(cached, "w") as archive:
            archive.writestr(f"{folder}/Jellyfin.Plugin.Example.dll", b"MZ\x00" + stamped.encode() + b"\x00")
            metadata = {"guid": GUID, "name": "Example", "version": version, "targetAbi": "12.0.0.0"}
            metadata.update(meta or {})
            archive.writestr(f"{folder}/meta.json", json.dumps(metadata))
            for name in extra:
                archive.writestr(f"{folder}/{name}", b"MZ")
        return {
            "version": version,
            "targetAbi": "12.0.0.0",
            "sourceUrl": url,
            "checksum": hashlib.md5(cached.read_bytes()).hexdigest(),
        }

    def catalogue(self, *versions, name="manifest.json"):
        Api.catalogues[name] = json.dumps([{"guid": GUID, "name": "Example", "versions": list(versions)}])

    def audit(self, *args):
        env = {
            **os.environ,
            "AUDIT_CACHE": str(self.cache),
            "AUDIT_GIT_BASE": f"file://{self.root / 'git'}",
            "GITHUB_API_URL": f"http://127.0.0.1:{self.server.server_address[1]}",
        }
        env.pop("GITHUB_TOKEN", None)
        return subprocess.run([str(SCRIPT), *args, str(self.sources)], env=env,
                              capture_output=True, text=True)

    def assertPasses(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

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


if __name__ == "__main__":
    unittest.main()
