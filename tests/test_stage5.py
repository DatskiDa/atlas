"""Autonomous Stage 5 tests: static manifest checks, version-bound reports, and feed exclusion."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from atlas import cli, feed, security, storage


def make_raw_repo(
    repo_id: int,
    full_name: str,
    stars: int,
    pushed_at: str,
) -> dict[str, object]:
    return {
        "id": repo_id,
        "private": False,
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "description": "Synthetic AI project",
        "stargazers_count": stars,
        "pushed_at": pushed_at,
    }


class TestStage5Security(unittest.TestCase):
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

    def test_unverified_new_version_does_not_inherit_old_report(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            # Day 1: repo at version v1 (pushed_at = 2026-12-28T10:00:00Z)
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
                        version_ref="2026-12-28T10:00:00Z",
                        check_kind="dependencies",
                        checked_at="2026-12-28T12:05:00Z",
                        scope="requirements.txt",
                        status="no_findings",
                        summary="Обнаружений нет",
                    ),
                )

                # For v1: verified
                label_v1, excluded_v1 = security.get_version_security_status(
                    conn, 1, "2026-12-28T10:00:00Z"
                )
                self.assertIn("Проверено", label_v1)
                self.assertFalse(excluded_v1)

                # For new v2 (pushed_at changed): MUST NOT inherit v1 report
                label_v2, excluded_v2 = security.get_version_security_status(
                    conn, 1, "2026-12-29T10:00:00Z"
                )
                self.assertEqual(label_v2, security.UNVERIFIED_LABEL)
                self.assertFalse(excluded_v2)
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
                        version_ref="2026-12-29T09:00:00Z",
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
