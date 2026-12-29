"""Autonomous Stage 2 tests: known-repo refresh and daily SQL history."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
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

            _run_id, _obs, accepted, rejected = cli.refresh_known(
                db_path=db_path,
                run_id="day2-refresh",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=fake_refresh,
            )

            self.assertEqual(seen_ids, [10, 20])
            self.assertEqual(accepted, 2)
            self.assertEqual(rejected, 0)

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
