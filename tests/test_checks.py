"""Local file checks with synthetic data. No external requests."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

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
