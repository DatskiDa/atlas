"""Autonomous Stage 5 tests: static manifest checks, version-bound reports, and feed exclusion."""

from __future__ import annotations

import base64
import io
import sys
from contextlib import closing, redirect_stdout
from unittest.mock import patch
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from atlas import cli, dependencies, feed, security, storage


def make_raw_repo(
    repo_id: int,
    full_name: str,
    stars: int,
    pushed_at: str,
) -> dict[str, object]:
    return {
        "id": repo_id,
        "private": False,
        "commit_sha": f"{repo_id:040x}",
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "description": "Synthetic AI project",
        "stargazers_count": stars,
        "pushed_at": pushed_at,
    }


class TestStage5Security(unittest.TestCase):
    def test_osv_rejects_incomplete_results(self) -> None:
        for response in ({}, {"results": []}, {"results": [{"next_page_token": "more"}]},
                         {"results": [{"vulns": [None]}]}):
            with patch.object(dependencies, "_request", return_value=response):
                with self.assertRaises(dependencies.CheckError):
                    dependencies.check_osv("requirements.txt", "demo==1.0")

    def test_osv_reports_skipped_ranges_and_only_sends_pins(self) -> None:
        content = '{"dependencies": {"fixed": "1.2.3", "other": "^1.0.0"}}'
        with patch.object(dependencies, "_request", return_value={"results": [{}]}) as post:
            status, summary = dependencies.check_osv("package.json", content)
        self.assertEqual(status, "warning")
        self.assertIn("пропущено 1", summary)
        post.assert_called_once_with(dependencies.OSV_URL, {"queries": [
            {"package": {"ecosystem": "npm", "name": "fixed"}, "version": "1.2.3"},
        ]})

    def test_osv_match_is_not_automatically_critical(self) -> None:
        response = {"results": [{"vulns": [{"id": "TEST-001"}]}]}
        with patch.object(dependencies, "_request", return_value=response):
            status, summary = dependencies.check_osv("requirements.txt", "demo==1.0")
        self.assertEqual(status, "warning")
        self.assertIn("TEST-001", summary)

    def test_private_and_renamed_projects_stop_before_manifest_lookup(self) -> None:
        for repo in ({"id": 1, "full_name": "org/demo", "private": True, "visibility": "private"},
                     {"id": 1, "full_name": "org/other", "private": False, "visibility": "public"}):
            with patch.object(dependencies, "_request", return_value=repo) as request:
                with self.assertRaises(dependencies.CheckError):
                    dependencies.public_head(1, "org/demo")
                request.assert_called_once()

    def test_manifest_rejects_size_mismatch(self) -> None:
        bad = {"path": "requirements.txt", "type": "file", "size": 9,
               "encoding": "base64", "content": "YQ=="}
        with patch.object(dependencies, "_request", return_value=bad):
            with self.assertRaises(dependencies.CheckError):
                dependencies.read_manifest({"full_name": "org/demo", "commit_sha": "a" * 40},
                                           "requirements.txt")

    def test_report_for_wrong_commit_rolls_back_snapshot(self) -> None:
        from compass.validation import validate_batch

        conn = storage.connect(":memory:")
        self.addCleanup(conn.close)
        storage.init_db(conn)
        repo = make_raw_repo(1, "org/demo", 10, "2026-01-01T00:00:00Z")
        report = security.SecurityReport("r", 1, "b" * 40, "dependencies",
                                         "2026-01-01T00:00:00Z", "requirements.txt", "error", "offline")
        with self.assertRaises(ValueError):
            storage.save_run(conn, "bad", "2026-01-01T00:00:00Z", "check",
                             validate_batch([repo]).accepted, [], report=report)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 0)

    def test_no_pins_no_network(self) -> None:
        with patch.object(dependencies, "_request") as request:
            with self.assertRaises(dependencies.CheckError):
                dependencies.check_osv("requirements.txt", "demo>=1.0")
            request.assert_not_called()

    def test_check_cli_saves_snapshot_and_error_for_exact_commit(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "atlas.db"
            repo = make_raw_repo(1, "org/demo", 10, "2026-01-01T00:00:00Z")
            del repo["commit_sha"]
            repo["visibility"] = "public"
            cli.run_once(db, fetcher=lambda *_: [repo], observed_at="2025-01-01T00:00:00Z")
            sha = "b" * 40
            content = b"demo==1.0"
            manifest = {"path": "requirements.txt", "type": "file", "size": len(content),
                        "encoding": "base64", "content": base64.b64encode(content).decode()}
            for code, answer in [(0, {"results": [{}]}), (1, dependencies.CheckError("offline"))]:
                responses = [repo, {"sha": sha}, manifest, answer]
                with patch.object(dependencies, "_request", side_effect=responses) as request:
                    with redirect_stdout(io.StringIO()):
                        self.assertEqual(cli.main(["--db", str(db), "--check-dependencies", "1"]), code)
                self.assertTrue(request.call_args_list[2].args[0].endswith("?ref=" + sha))
            with closing(storage.connect(db)) as conn:
                rows = conn.execute("SELECT version_ref, status FROM security_reports ORDER BY rowid")
                self.assertEqual([tuple(r) for r in rows], [(sha, "no_findings"), (sha, "error")])
                self.assertEqual(conn.execute(
                    "SELECT count(*) FROM snapshots WHERE commit_sha = ?", (sha,)
                ).fetchone()[0], 2)
                self.assertIn("Ошибка", security.get_version_security_status(conn, 1, sha)[0])

    def test_missing_advisories_are_not_a_clean_scan(self) -> None:
        for missing in (None, {}):
            status, _ = security.inspect_dependency_manifest("requirements.txt", "demo==1.0", missing)
            self.assertEqual(status, "error")

    def test_latest_result_per_scope_and_unresolved_critical(self) -> None:
        conn = storage.connect(":memory:")
        self.addCleanup(conn.close)
        storage.init_db(conn)
        conn.execute("INSERT INTO repositories VALUES (1, 'org/demo', 'https://github.com/org/demo', NULL)")

        def add(day, status, scope="requirements.txt"):
            security.save_security_report(conn, security.SecurityReport(
                str(day), 1, "a" * 40, "dependencies", f"2026-01-0{day}T00:00:00Z",
                scope, status, "result",
            ))
            return security.get_version_security_status(conn, 1, "a" * 40)

        add(1, "no_findings")
        self.assertIn("Ошибка", add(2, "error")[0])
        self.assertIn("Ошибка", add(3, "no_findings", "package.json")[0])
        self.assertTrue(add(4, "critical")[1])
        self.assertTrue(add(5, "error")[1])
        self.assertFalse(add(6, "no_findings")[1])
        self.assertFalse(add(8, "warning", "other")[1])
        self.assertIn("Предупреждение", add(7, "no_findings")[0])

    def test_static_manifest_inspection(self) -> None:
        advisories = {"vulnerable-pkg==1.0.0": "CVE-2026-0001 remote code execution"}

        status, summary = security.inspect_dependency_manifest(
            "requirements.txt",
            "requests==2.32.0\nvulnerable-pkg==1.0.0\n",
            known_advisories=advisories,
        )
        self.assertEqual(status, "critical")
        self.assertIn("CVE-2026-0001", summary)

        status_ok, summary_ok = security.inspect_dependency_manifest(
            "package.json",
            '{"dependencies": {"lodash": "4.17.21"}}',
            known_advisories=advisories,
        )
        self.assertEqual(status_ok, "no_findings")
        self.assertIn("не гарантирует безопасность", summary_ok)

        status_err, _ = security.inspect_dependency_manifest("package.json", "{broken json")
        self.assertEqual(status_err, "error")

    def test_legacy_timestamp_cannot_be_used_as_a_commit(self) -> None:
        conn = storage.connect(":memory:")
        self.addCleanup(conn.close)
        storage.init_db(conn)
        with self.assertRaises(ValueError):
            security.save_security_report(conn, security.SecurityReport(
                "old", 1, "2026-01-01T00:00:00Z", "dependencies",
                "2026-01-02T00:00:00Z", "requirements.txt", "no_findings", "old",
            ))

    def test_unverified_new_version_does_not_inherit_old_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            # First known commit
            cli.run_once(
                db_path=db_path,
                run_id="day1",
                observed_at="2026-12-28T12:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(1, "org/tool", stars=50, pushed_at="2026-12-28T10:00:00Z")
                ],
            )

            conn = storage.connect(db_path)
            try:
                security.save_security_report(
                    conn,
                    security.SecurityReport(
                        report_id="rep-v1",
                        repo_id=1,
                        version_ref=f"{1:040x}",
                        check_kind="dependencies",
                        checked_at="2026-12-28T12:05:00Z",
                        scope="requirements.txt",
                        status="no_findings",
                        summary="Обнаружений нет",
                    ),
                )

                # For v1: verified
                label_v1, excluded_v1 = security.get_version_security_status(
                    conn, 1, f"{1:040x}"
                )
                self.assertIn("Проверено", label_v1)
                self.assertFalse(excluded_v1)

                # A different SHA with the same timestamp must not inherit the report.
                label_v2, excluded_v2 = security.get_version_security_status(
                    conn, 1, "f" * 40
                )
                self.assertEqual(label_v2, security.UNVERIFIED_LABEL)
                self.assertFalse(excluded_v2)
                for hour, version in enumerate((None, "f" * 40), 12):
                    changed = make_raw_repo(1, "org/tool", 51, "2026-12-28T10:00:00Z")
                    changed["commit_sha"] = version
                    cli.run_once(db_path, observed_at=f"2026-12-29T{hour}:00:00Z",
                                 fetcher=lambda *_: [changed])
                    daily = feed.build_daily_feed(conn, "2026-12-29")
                    self.assertEqual(daily.growing[0].security_status, "Не проверено")
            finally:
                conn.close()

    def test_critical_finding_excludes_project_from_daily_feed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            cli.run_once(
                db_path=db_path,
                run_id="day1",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(1, "org/safe-new", stars=30, pushed_at="2026-12-29T08:00:00Z"),
                    make_raw_repo(2, "org/critical-new", stars=90, pushed_at="2026-12-29T09:00:00Z"),
                ],
            )

            conn = storage.connect(db_path)
            try:
                security.save_security_report(
                    conn,
                    security.SecurityReport(
                        report_id="rep-crit",
                        repo_id=2,
                        version_ref=f"{2:040x}",
                        check_kind="dependencies",
                        checked_at="2026-12-29T12:10:00Z",
                        scope="requirements.txt",
                        status="critical",
                        summary="CVE-2026-9999",
                    ),
                )
                daily = feed.build_daily_feed(conn, "2026-12-29")
            finally:
                conn.close()

            # Repo 2 is excluded despite having more stars
            self.assertEqual([i.repo_id for i in daily.new_finds], [1])
            self.assertEqual(daily.new_finds[0].security_status, "Не проверено")


if __name__ == "__main__":
    unittest.main()
