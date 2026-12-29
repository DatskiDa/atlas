"""Local file checks with synthetic data. No external requests."""

import hashlib
import io
import json
import tempfile
from contextlib import closing, redirect_stdout
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from atlas import cli, releases, security, storage
from atlas import dependencies as dep


class WorkerTests(unittest.TestCase):
    def test_isolated_worker_parses_pins(self):
        self.assertEqual(dep.pinned_packages("requirements.txt", "example==1.2"),
                         ([("example", "1.2")], 0))

    def test_timeout_never_becomes_a_clean_result(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("test", 15)):
            with self.assertRaises(dep.CheckError):
                dep.run_worker("requirements.txt", b"demo==1.0")

    def test_oversize_manifest_does_not_start_worker(self):
        with patch.object(subprocess, "run") as run:
            with self.assertRaises(dep.CheckError):
                dep.run_worker("package.json", b"X" * (dep.MAX_MANIFEST_BYTES + 1))
            run.assert_not_called()


class LockTests(unittest.TestCase):
    def test_npm_nested_and_deduplicated(self):
        for version in (2, 3):
            content = json.dumps({"lockfileVersion": version, "packages": {
                "": {}, "node_modules/a": {"version": "1.0.0"},
                "node_modules/a/node_modules/@team/b": {"version": "2.0.0"},
                "node_modules/@team/b": {"version": "2.0.0"},
                "node_modules/local": {"link": True},
            }})
            self.assertEqual(dep.pinned_packages("package-lock.json", content),
                             ([("a", "1.0.0"), ("@team/b", "2.0.0")], 1))

    def test_python_lock_and_skipped_directory(self):
        content = """lock-version = "1.0"
[[packages]]
name = "alpha"
version = "2.5"
[[packages]]
name = "local"
directory = {path = "."}
"""
        self.assertEqual(dep.pinned_packages("pylock.toml", content), ([("alpha", "2.5")], 1))

    def test_warning_from_second_batch(self):
        packages = {f"node_modules/p{i}": {"version": "1.0.0"} for i in range(101)}
        content = json.dumps({"lockfileVersion": 3, "packages": packages})
        answers = [{"results": [{}] * 100}, {"results": [{"vulns": [{"id": "TEST"}]}]}]
        with patch.object(dep, "_request", side_effect=answers) as send:
            status, summary = dep.check_osv("package-lock.json", content)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(status, "warning")
        self.assertIn("p100", summary)

    def test_unknown_lock_format(self):
        with self.assertRaises(dep.CheckError):
            dep.pinned_packages("package-lock.json", '{"lockfileVersion":1}')


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "example.txt"
        self.data = b"Atlas test fixture"
        self.path.write_bytes(self.data)
        self.sha = "a" * 40
        self.digest = hashlib.sha256(self.data).hexdigest()
        self.asset = releases.Asset(self.sha, "v1", self.path.name, len(self.data), self.digest)

    def test_missing_digest_stops_check(self):
        release = {"tag_name": "v1", "assets": [{"name": self.path.name, "state": "uploaded"}]}
        with patch.object(dep, "public_repo"), patch.object(dep, "_request", return_value=release):
            with self.assertRaisesRegex(dep.CheckError, "SHA-256"):
                releases.latest_asset(1, "owner/repo", self.path.name)

    def test_changed_file_is_never_reported_as_the_published_asset(self):
        self.path.write_bytes(b"x" * len(self.data))
        with patch.object(sys, "platform", "win32"), patch.object(dep, "run_worker") as worker:
            with self.assertRaisesRegex(dep.CheckError, "SHA-256"):
                releases.scan_asset(self.asset, self.path)
            worker.assert_not_called()

    def test_unavailable_provider_never_returns_a_success(self):
        with patch.object(sys, "platform", "win32"), patch.object(
            dep, "run_worker", side_effect=dep.CheckError("provider unavailable")
        ):
            self.assertEqual(releases.scan_asset(self.asset, self.path)[0], "error")

    def test_release_cli_binds_critical_report_to_tag_and_digest(self):
        db = self.path.parent / "atlas.db"
        repo = dict(id=1, full_name="owner/repo", private=False, visibility="public")
        release = {"tag_name": "v1", "assets": [{
            "name": self.path.name, "size": len(self.data),
            "state": "uploaded", "digest": "sha256:" + self.digest,
        }]}
        with closing(storage.connect(db)) as conn:
            storage.init_db(conn)
            with conn:
                conn.execute("INSERT INTO repositories VALUES (1, 'owner/repo', 'https://github.com/owner/repo', NULL)")
                conn.execute("INSERT INTO public_repositories VALUES (1)")
            with patch.object(dep, "_request", side_effect=[repo, release, {"sha": self.sha}]) as req, \
                    patch.object(dep, "run_worker", return_value=["critical", "blocked"]) as worker, \
                    patch.object(sys, "platform", "win32"), redirect_stdout(io.StringIO()):
                code = cli.main(["--db", str(db), "--check-release", "1", "--file", str(self.path)])
            self.assertEqual(code, 2)
            worker.assert_called_once_with("asset", self.data)
            self.assertTrue(req.call_args.args[0].endswith("refs%2Ftags%2Fv1"))
            self.assertTrue(security.get_version_security_status(conn, 1, self.sha)[1])
            self.assertFalse(security.get_version_security_status(conn, 1, "b" * 40)[1])
            row = conn.execute("SELECT scope FROM security_reports").fetchone()
            self.assertIn(self.digest, row[0])
            self.assertNotIn(self.folder.name, row[0])
