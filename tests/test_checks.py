"""Local file checks with synthetic data. No external requests."""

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
