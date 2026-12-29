"""Autonomous Stage 4 tests: daily feed selection, explanations, and repeat cooldown."""

from __future__ import annotations

import io
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from atlas import cli, feed, security, storage


def make_raw_repo(
    repo_id: int,
    full_name: str,
    stars: int,
    description: str = "Synthetic AI utility",
    pushed_at: str = "2026-12-29T08:00:00Z",
) -> dict[str, object]:
    return {
        "id": repo_id,
        "private": False,
        "commit_sha": f"{repo_id:040x}",
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "description": description,
        "stargazers_count": stars,
        "pushed_at": pushed_at,
    }


class TestStage4FeedSelection(unittest.TestCase):
    def test_publication_pins_snapshots_and_rechecks_visibility_and_reports(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            day = "2026-01-01"
            items = [make_raw_repo(i, f"org/tool-{i}", i) for i in (1, 2, 3)]
            cli.run_once(path, observed_at=day + "T08:00:00Z", fetcher=lambda *_: items)
            conn = storage.connect(path)
            try:
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(["--db", str(path), "--publish-feed", day]), 0)
                first = feed.read_daily_feed(conn, day)
                self.assertEqual([i.repo_id for i in first.new_finds], [3, 2, 1])
                cli.run_once(path, observed_at=day + "T16:00:00Z",
                             fetcher=lambda *_: [make_raw_repo(1, "org/renamed", 999)])
                self.assertEqual(feed.publish_daily_feed(conn, day), first)
                self.assertEqual(feed.read_daily_feed(conn, day), first)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM feed_items").fetchone()[0], 3)
                with conn:
                    conn.execute("DELETE FROM public_repositories WHERE repo_id = 2")
                security.save_security_report(conn, security.SecurityReport(
                    "scan", 3, str(items[2]["commit_sha"]), "dependencies",
                    "2026-01-02T10:00:00Z", "manifest", "critical", "finding",
                ))
                self.assertEqual(feed.read_daily_feed(conn, day).new_finds, [first.new_finds[2]])
                with conn:
                    conn.execute("DELETE FROM public_repositories")
                self.assertEqual(feed.publish_daily_feed(conn, day).new_finds, [])
            finally:
                conn.close()

    def test_failed_publication_rolls_back_all_rows(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            cli.run_once(path, observed_at="2026-01-01T10:00:00Z", fetcher=lambda *_: [
                make_raw_repo(1, "org/a", 10), make_raw_repo(2, "org/b", 5)
            ])
            conn = storage.connect(path)
            try:
                conn.execute("""
                    CREATE TEMP TRIGGER stop_publish BEFORE INSERT ON feed_items
                    WHEN NEW.position = 1 BEGIN SELECT RAISE(ABORT, 'interrupted'); END
                """)
                with self.assertRaises(sqlite3.IntegrityError):
                    feed.publish_daily_feed(conn, "2026-01-01")
                self.assertIsNone(storage.fetch_edition(conn, "2026-01-01"))
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM feed_items").fetchone()[0], 0)
            finally:
                conn.close()

    def test_empty_preview_does_not_lock_publication(self) -> None:
        conn = storage.connect(":memory:")
        self.addCleanup(conn.close)
        storage.init_db(conn)
        feed.publish_daily_feed(conn, "2026-01-01")
        self.assertIsNone(storage.fetch_edition(conn, "2026-01-01"))

    def test_security_queries_are_batched(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            cli.run_once(path, observed_at="2026-01-01T12:00:00Z", fetcher=lambda *_: [
                make_raw_repo(i, f"org/tool-{i}", i) for i in range(1, 402)
            ])
            conn = storage.connect(path)
            try:
                statements = []
                conn.set_trace_callback(statements.append)
                daily = feed.build_daily_feed(conn, "2026-01-01")
                self.assertEqual(daily.new_finds[0].repo_id, 401)
                self.assertEqual(sum("security_reports" in sql for sql in statements), 2)
            finally:
                conn.close()

    def test_preview_does_not_change_tomorrows_feed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            for day in (1, 2):
                cli.run_once(path, observed_at=f"2026-01-0{day}T12:00:00Z",
                             fetcher=lambda *_: [make_raw_repo(1, "org/tool", stars=day)])
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["--db", str(path), "--feed", "2026-01-01"]), 0)
            conn = storage.connect(path)
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM feed_editions").fetchone()[0], 0)
                self.assertEqual([i.repo_id for i in feed.build_daily_feed(conn, "2026-01-02").growing], [1])
            finally:
                conn.close()

    def test_separates_new_small_and_old_popular_projects(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            # Day 1: old popular project (50_000 stars) + medium project (100 stars)
            cli.run_once(
                db_path=db_path,
                run_id="day1",
                observed_at="2026-12-28T12:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(1, "giant/old-popular", stars=50000),
                    make_raw_repo(2, "team/fast-grower", stars=100),
                ],
            )

            # Day 2:
            # - old popular has 0 growth (still 50_000) -> should NOT be selected
            # - medium project grew +40 (100 -> 140) -> goes to growing
            # - new small project (12 stars) first seen today -> goes to new_finds
            cli.run_once(
                db_path=db_path,
                run_id="day2",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(1, "giant/old-popular", stars=50000),
                    make_raw_repo(2, "team/fast-grower", stars=140),
                    make_raw_repo(3, "indie/new-small-tool", stars=12),
                ],
            )

            conn = storage.connect(db_path)
            try:
                daily = feed.build_daily_feed(conn, "2026-12-29")
            finally:
                conn.close()

            self.assertEqual([i.repo_id for i in daily.new_finds], [3])
            self.assertEqual([i.repo_id for i in daily.growing], [2])
            self.assertIn("Новая находка", daily.new_finds[0].selection_reason)
            self.assertIn("+40", daily.growing[0].selection_reason)
            self.assertEqual(daily.new_finds[0].security_status, "Не проверено")

    def test_cooldown_prevents_immediate_repeat_in_feed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            cli.run_once(
                db_path=db_path,
                run_id="day1",
                observed_at="2026-12-28T12:00:00Z",
                fetcher=lambda _q, _l: [make_raw_repo(10, "org/steady-grower", stars=100)],
            )
            cli.run_once(
                db_path=db_path,
                run_id="day2",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=lambda _q, _l: [make_raw_repo(10, "org/steady-grower", stars=120)],
            )
            cli.run_once(
                db_path=db_path,
                run_id="day3",
                observed_at="2026-12-30T12:00:00Z",
                fetcher=lambda _q, _l: [make_raw_repo(10, "org/steady-grower", stars=150)],
            )

            conn = storage.connect(db_path)
            try:
                day2_feed = feed.publish_daily_feed(
                    conn, "2026-12-29", cooldown_days=7
                )
                day3_feed = feed.build_daily_feed(
                    conn, "2026-12-30", cooldown_days=7
                )
            finally:
                conn.close()

            self.assertEqual([i.repo_id for i in day2_feed.growing], [10])
            self.assertEqual(day3_feed.growing, [])

    def test_cli_feed_prints_sections_reasons_and_security_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            cli.run_once(
                db_path=db_path,
                run_id="day1",
                observed_at="2026-12-28T12:00:00Z",
                fetcher=lambda _q, _l: [make_raw_repo(2, "team/grower", stars=50)],
            )
            cli.run_once(
                db_path=db_path,
                run_id="day2",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(2, "team/grower", stars=75),
                    make_raw_repo(3, "indie/fresh", stars=9),
                ],
            )

            stdout_buf = io.StringIO()
            with redirect_stdout(stdout_buf):
                exit_code = cli.main(["--db", str(db_path), "--feed", "2026-12-29"])

            self.assertEqual(exit_code, 0)
            out = stdout_buf.getvalue()
            self.assertIn("## Новые находки", out)
            self.assertIn("## Растущие проекты", out)
            self.assertIn("Почему в ленте:", out)
            self.assertIn("Проверка: Не проверено", out)


if __name__ == "__main__":
    unittest.main()
