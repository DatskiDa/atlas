import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from atlas import daily, storage


class DailyTests(unittest.TestCase):
    @patch("atlas.daily.cli.main")
    def test_monitor_records_failure_and_retry(self, command):
        from voyager.github import _observe_quota

        def blocked(args):
            _observe_quota({"X-RateLimit-Resource": "search", "X-RateLimit-Limit": "30",
                            "X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1234"})
            return 2

        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            command.side_effect = blocked
            self.assertEqual(daily.monitored_collect(db, 10, 0), 2)
            command.side_effect = [0, 0]
            self.assertEqual(daily.monitored_collect(db, 10, 0), 0)
            conn = storage.connect(db)
            try:
                stats = storage.monitor_stats(conn)
                self.assertEqual(stats["success_pct"], 50)
                self.assertEqual(stats["quotas"]["search"]["Remaining"], 0)
                self.assertEqual([a["stage"] for a in stats["attempts"]], ["publish", "discovery"])
                self.assertTrue(all(a["duration_ms"] >= 0 for a in stats["attempts"]))
                conn.execute("INSERT INTO feed_editions(feed_date) VALUES (date('now'))")
                conn.commit()
                self.assertEqual(daily.monitored_collect(db, 10, 0), 0)
                self.assertEqual(storage.monitor_stats(conn)["finished"], 2)
            finally:
                conn.close()

    @patch("atlas.daily.cli.main")
    def test_published_day_skips_network(self, command):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test.db"
            conn = storage.connect(db)
            try:
                storage.init_db(conn)
                conn.execute("INSERT INTO feed_editions(feed_date) VALUES (?)",
                             (daily.cli.utc_now_iso()[:10],))
                conn.commit()
            finally:
                conn.close()
            self.assertEqual(daily.collect(db, 10, 40), 0)
            command.assert_not_called()

    @patch("atlas.daily.cli.main", return_value=0)
    @patch("atlas.daily.cli.refresh_known")
    def test_full_refresh_continues_after_ten_batches(self, refresh, command):
        batch = daily.cli.RunResult("batch", "", 100, [])
        tail = daily.cli.RunResult("tail", "", 3, [])
        empty = daily.cli.RunResult("done", "", 0, [])
        refresh.side_effect = [batch] * 10 + [tail, empty]
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(daily.collect(Path(tmp) / "db", 10), 0)
        self.assertEqual(refresh.call_count, 12)
        self.assertTrue(all(c.kwargs["daily_limit"] == 100 for c in refresh.call_args_list))
        self.assertIn("--publish-feed", command.call_args.args[0])

    def test_rotation(self):
        conn = storage.connect(":memory:")
        self.addCleanup(conn.close)
        storage.init_db(conn)
        conn.executescript("""
            INSERT INTO repositories(repo_id, full_name, html_url)
            VALUES (1,'a/b','x'), (2,'a/c','y'), (3,'a/d','z');
            INSERT INTO public_repositories VALUES (2), (3);
            INSERT INTO runs VALUES ('new','2026-01-01T00:00:00Z','q',1,0),
                                    ('old','2025-12-30T00:00:00Z','q',1,0);
            INSERT INTO snapshots(repo_id,run_id,stars) VALUES (2,'new',1),(3,'old',2);
        """)
        self.assertEqual(storage.daily_refresh_ids(conn, "2026-01-01", 40), [3])
        self.assertEqual(storage.daily_refresh_ids(conn, "2026-01-02", 1), [3])

    @patch("atlas.daily.cli.main")
    @patch("atlas.daily.cli.refresh_known")
    def test_partial_run_never_publishes(self, refresh, command):
        command.return_value = 2
        self.assertEqual(daily.collect(Path("test.db"), 10, 40), 2)
        refresh.assert_not_called()
        command.assert_called_once()
        command.reset_mock()
        command.return_value = 0
        refresh.return_value = daily.cli.RunResult("run", "", 0, [], (
            daily.cli.FetchFailure(2, "timeout"),
        ))
        self.assertEqual(daily.collect(Path("test.db"), 10, 40), 2)
        command.assert_called_once()

    @patch("atlas.daily.cli.main", side_effect=[0, 1])
    @patch("atlas.daily.cli.refresh_known")
    def test_publication_error_propagates(self, refresh, command):
        refresh.return_value = daily.cli.RunResult("run", "", 0, [])
        self.assertEqual(daily.collect(Path("test.db"), 10, 40), 1)
        self.assertIn("--publish-feed", command.call_args.args[0])
