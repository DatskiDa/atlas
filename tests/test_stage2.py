"""Autonomous Stage 2 tests: known-repo refresh and daily SQL history."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from atlas import cli, storage


def make_raw_repo(
    repo_id: int,
    full_name: str,
    stars: int,
    pushed_at: str = "2026-12-28T10:00:00Z",
) -> dict[str, object]:
    return {
        "id": repo_id,
        "private": False,
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "description": f"Synthetic project {repo_id}",
        "stargazers_count": stars,
        "pushed_at": pushed_at,
    }


class TestStage2DailyHistory(unittest.TestCase):
    def test_old_feed_history_and_run_keep_observed_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            for day, name, description in [
                (1, "old", "Original"), (2, "middle", None), (4, "new", "Latest")
            ]:
                item = dict(make_raw_repo(1, f"org/{name}", day), description=description)
                cli.run_once(path, run_id=str(day), observed_at=f"2026-01-0{day}T00:00:00Z",
                             fetcher=lambda *_: [item])
            with closing(storage.connect(path)) as conn:
                for row in [storage.fetch_run_items(conn, "1")[0],
                            storage.fetch_daily_history(conn, "2026-01-01")[0],
                            storage.fetch_feed_candidates(conn, "2026-01-01")[0]]:
                    self.assertEqual(row["full_name"], "org/old")
                    self.assertEqual(row["html_url"], "https://github.com/org/old")
                    self.assertEqual(row["description"], "Original")
                self.assertIsNone(storage.fetch_feed_candidates(conn, "2026-01-02")[0]["description"])
                missing = storage.fetch_daily_history(conn, "2026-01-03")[0]
                self.assertEqual(missing["full_name"], "org/middle")
                self.assertEqual(missing["status"], "missing_target_day")

    def test_migrates_old_snapshot_without_inventing_description(self) -> None:
        conn = storage.connect(":memory:")
        self.addCleanup(conn.close)
        storage.init_db(conn)
        conn.executescript("""
            DROP TABLE snapshots;
            CREATE TABLE snapshots (repo_id INTEGER, run_id TEXT, stars INTEGER,
                                    pushed_at TEXT, observed_full_name TEXT);
            INSERT INTO repositories VALUES (1, 'org/new', 'https://github.com/org/new', 'New');
            INSERT INTO runs VALUES ('a', '2026-01-01T00:00:00Z', 'test', 1, 0);
            INSERT INTO snapshots VALUES (1, 'a', 42, NULL, 'org/old');
        """)
        storage.init_db(conn)
        storage.init_db(conn)
        item = storage.fetch_run_items(conn, "a")[0]
        self.assertEqual(item["html_url"], "https://github.com/org/old")
        self.assertIsNone(item["description"])

    def test_history_and_feed_resolve_tied_timestamps_the_same_way(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            for run, stars in [("b", 20), ("a", 10)]:
                cli.run_once(path, run_id=run, observed_at="2026-01-01T12:00:00Z",
                             fetcher=lambda *_: [make_raw_repo(1, "org/tool", stars)])
            with closing(storage.connect(path)) as conn:
                for fetch in (storage.fetch_daily_history, storage.fetch_feed_candidates):
                    rows = fetch(conn, "2026-01-01")
                    self.assertEqual([row["stars_today"] for row in rows], [20])

    def test_daily_delta_missing_days_and_renames(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            # Day 1 (two runs on the same UTC day: SQL must pick the latest one)
            cli.run_once(
                db_path=db_path,
                run_id="day1-morning",
                observed_at="2026-12-28T08:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(1, "org/alpha", stars=100),
                    make_raw_repo(2, "org/beta-old", stars=50),
                    make_raw_repo(3, "org/gamma", stars=20),
                ],
            )
            cli.run_once(
                db_path=db_path,
                run_id="day1-evening",
                observed_at="2026-12-28T20:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(1, "org/alpha", stars=110),
                    make_raw_repo(2, "org/beta-old", stars=55),
                    make_raw_repo(3, "org/gamma", stars=20),
                ],
            )

            # Day 2:
            # - repo 1 grew from 110 -> 130 (+20)
            # - repo 2 renamed org/beta-old -> org/beta-new and lost 2 stars (55 -> 53, delta -2)
            # - repo 3 missed Day 2 (missing_target_day -> delta None)
            # - repo 4 appeared for the first time on Day 2 (missing_previous_day -> delta None)
            cli.run_once(
                db_path=db_path,
                run_id="day2-evening",
                observed_at="2026-12-29T18:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(1, "org/alpha", stars=130),
                    make_raw_repo(2, "org/beta-new", stars=53),
                    make_raw_repo(4, "org/delta-new", stars=15),
                ],
            )

            conn = storage.connect(db_path)
            try:
                rows = storage.fetch_daily_history(conn, "2026-12-29")
            finally:
                conn.close()

            by_id = {row["repo_id"]: row for row in rows}
            self.assertEqual(set(by_id.keys()), {1, 2, 3, 4})

            # Repo 1: normal growth using latest Day 1 snapshot (110, not 100)
            self.assertEqual(by_id[1]["stars_prev_day"], 110)
            self.assertEqual(by_id[1]["stars_today"], 130)
            self.assertEqual(by_id[1]["stars_delta"], 20)
            self.assertEqual(by_id[1]["renamed"], 0)
            self.assertEqual(by_id[1]["status"], "ok")

            # Repo 2: renamed + negative delta
            self.assertEqual(by_id[2]["stars_delta"], -2)
            self.assertEqual(by_id[2]["renamed"], 1)
            self.assertEqual(by_id[2]["prev_full_name"], "org/beta-old")
            self.assertEqual(by_id[2]["today_full_name"], "org/beta-new")
            self.assertEqual(by_id[2]["status"], "ok")

            # Repo 3: missing on target day
            self.assertIsNone(by_id[3]["stars_delta"])
            self.assertEqual(by_id[3]["status"], "missing_target_day")

            # Repo 4: missing on previous day
            self.assertIsNone(by_id[4]["stars_delta"])
            self.assertEqual(by_id[4]["status"], "missing_previous_day")

            # Verify CLI --history output formatting
            stdout_buf = io.StringIO()
            with redirect_stdout(stdout_buf):
                exit_code = cli.main(["--db", str(db_path), "--history", "2026-12-29"])

            self.assertEqual(exit_code, 0)
            output = stdout_buf.getvalue()
            self.assertIn("+20", output)
            self.assertIn("нет данных", output)
            self.assertIn("переименован: org/beta-old -> org/beta-new", output)

    def test_refresh_known_updates_all_stored_repo_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            cli.run_once(
                db_path=db_path,
                run_id="day1",
                observed_at="2026-12-28T12:00:00Z",
                fetcher=lambda _q, _l: [
                    make_raw_repo(10, "org/tool-a", stars=40),
                    make_raw_repo(20, "org/tool-b", stars=80),
                ],
            )

            seen_ids: list[int] = []

            def fake_refresh(ids: list[int]) -> list[dict[str, object]]:
                seen_ids.extend(ids)
                return [
                    make_raw_repo(10, "org/tool-a", stars=45),
                    make_raw_repo(20, "org/tool-b-renamed", stars=90),
                ]

            result = cli.refresh_known(
                db_path=db_path,
                run_id="day2-refresh",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=fake_refresh,
            )

            self.assertEqual(seen_ids, [10, 20])
            self.assertEqual(result.accepted, 2)
            self.assertEqual(result.rejections, [])

            conn = storage.connect(db_path)
            try:
                rows = storage.fetch_daily_history(conn, "2026-12-29")
            finally:
                conn.close()

            by_id = {row["repo_id"]: row for row in rows}
            self.assertEqual(by_id[10]["stars_delta"], 5)
            self.assertEqual(by_id[20]["stars_delta"], 10)
            self.assertEqual(by_id[20]["renamed"], 1)


if __name__ == "__main__":
    unittest.main()
