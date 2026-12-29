"""Autonomous Stage 1 tests using synthetic data and temporary SQLite."""

from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from atlas import cli, storage
from compass.validation import validate_batch
from voyager.github import VoyagerError
from voyager import github


def make_raw_repo(
    repo_id: int = 101,
    full_name: str = "example/ai-tool",
    html_url: str = "https://github.com/example/ai-tool",
    description: str | None = "Synthetic AI project",
    stars: int = 42,
    pushed_at: str | None = "2026-12-28T10:00:00Z",
) -> dict[str, object]:
    return {
        "id": repo_id,
        "private": False,
        "full_name": full_name,
        "html_url": html_url,
        "description": description,
        "stargazers_count": stars,
        "pushed_at": pushed_at,
        "extra_field": "ignored_by_contract",
    }


class TestCompassValidation(unittest.TestCase):
    def test_malformed_and_mismatched_urls_do_not_stop_the_batch(self) -> None:
        result = validate_batch([
            make_raw_repo(html_url="https://["),
            make_raw_repo(html_url="https://github.com/other/project"),
            make_raw_repo(html_url="https://github.com/example/ai-tool/issues"),
            make_raw_repo(html_url="https://github.com/Example/AI-tool/"),
        ])
        self.assertEqual([r.field for r in result.rejected], ["html_url"] * 3)
        self.assertEqual(len(result.accepted), 1)

    def test_only_explicit_public_repositories_are_accepted(self) -> None:
        unknown = make_raw_repo()
        del unknown["private"]
        result = validate_batch([
            unknown, dict(unknown, private=True), dict(unknown, private=0),
            dict(unknown, private=False, visibility="internal"), make_raw_repo(),
        ])
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual([r.field for r in result.rejected], ["private"] * 4)

    def test_accepts_null_description_and_extra_fields(self) -> None:
        raw = [make_raw_repo(description=None, pushed_at=None)]
        result = validate_batch(raw)
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(len(result.rejected), 0)
        self.assertIsNone(result.accepted[0].description)
        self.assertIsNone(result.accepted[0].pushed_at)

    def test_rejects_invalid_types_with_field_and_reason(self) -> None:
        raw = [
            make_raw_repo(repo_id="not-an-int"),  # type: ignore[arg-type]
            make_raw_repo(repo_id=202, stars=-5),
            make_raw_repo(repo_id=203, html_url="http://example.com/a/b"),
            make_raw_repo(repo_id=204, stars=True),  # type: ignore[arg-type]
        ]
        result = validate_batch(raw)
        self.assertEqual(len(result.accepted), 0)
        self.assertEqual(len(result.rejected), 4)
        self.assertEqual([r.field for r in result.rejected], ["id", "stargazers_count", "html_url", "stargazers_count"])

    def test_deduplicates_repo_id_within_batch(self) -> None:
        raw = [
            make_raw_repo(repo_id=301, stars=10),
            make_raw_repo(repo_id=301, stars=99),
        ]
        result = validate_batch(raw)
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(result.accepted[0].stars, 10)
        self.assertEqual(len(result.rejected), 1)
        self.assertEqual(result.rejected[0].field, "id")
        self.assertIn("duplicate", result.rejected[0].reason)


class TestAtlasStorageAndCli(unittest.TestCase):
    def test_rate_limit_preserves_success_and_records_unattempted_ids(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            items = [make_raw_repo(repo_id=i) for i in (1, 2, 3)]
            cli.run_once(path, fetcher=lambda *_: items)
            responses = [items[0], github.VoyagerRateLimitError("limit", status=403)]
            with mock.patch.object(github, "fetch_repository_by_id", side_effect=responses) as fetch:
                result = cli.refresh_known(path, run_id="limited")
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(result.accepted, 1)
            conn = storage.connect(path)
            try:
                rows = conn.execute(
                    "SELECT repo_id, attempted, http_status FROM ingestion_errors "
                    "WHERE run_id = 'limited' ORDER BY repo_id"
                )
                self.assertEqual([tuple(r) for r in rows], [(2, 1, 403), (3, 0, None)])
                self.assertEqual(len(storage.fetch_run_items(conn, "limited")), 1)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM public_repositories").fetchone()[0], 3)
            finally:
                conn.close()

    def test_refresh_continues_after_unavailable_repository(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            items = [make_raw_repo(repo_id=i) for i in (1, 2, 3)]
            cli.run_once(path, fetcher=lambda *_: items, run_id="seed")
            errors = io.StringIO()
            responses = [items[0], github.VoyagerHTTPError(404), items[2]]
            with mock.patch.object(github, "fetch_repository_by_id", side_effect=responses), \
                    redirect_stderr(errors), redirect_stdout(io.StringIO()):
                code = cli.main(["--db", str(path), "--refresh-known"])
            self.assertEqual(code, 2)
            self.assertIn("ID 2", errors.getvalue())
            self.assertIn("404", errors.getvalue())
            conn = storage.connect(path)
            try:
                self.assertEqual(storage.list_known_repo_ids(conn), [1, 2, 3])
                for query in ("SELECT repo_id FROM snapshots WHERE run_id != 'seed'",
                              "SELECT repo_id FROM public_repositories"):
                    self.assertEqual({r[0] for r in conn.execute(query)}, {1, 3})
            finally:
                conn.close()

    def test_rejection_log_is_idempotent_and_does_not_store_private_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            batch = [make_raw_repo(), dict(make_raw_repo(repo_id=202), private=True)]
            for _ in range(2):
                cli.run_once(path, run_id="same-run", fetcher=lambda *_: batch)
            conn = storage.connect(path)
            try:
                rows = conn.execute(
                    "SELECT run_id, record_index, field_name, reason, rejected "
                    "FROM validation_errors JOIN runs USING (run_id)"
                ).fetchall()
                self.assertEqual([tuple(row) for row in rows], [
                    ("same-run", 1, "private", "repository must be public", 1)
                ])
                self.assertEqual(storage.list_known_repo_ids(conn), [101])
            finally:
                conn.close()

    def test_cli_explains_rejections_in_both_modes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            for fetcher, flags in [("search_repositories", []),
                                   ("fetch_repositories_by_ids", ["--refresh-known"])]:
                output = io.StringIO()
                batch = [make_raw_repo(), make_raw_repo(repo_id=102, stars=-1)]
                with mock.patch.object(cli, fetcher, return_value=batch), redirect_stdout(output):
                    self.assertEqual(cli.main(["--db", str(path), *flags]), 0)
                self.assertIn("[stargazers_count]", output.getvalue())
                self.assertIn("must be an integer", output.getvalue())

    def test_private_refresh_removes_previous_feed_candidate(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "atlas.db"
            cli.run_once(path, observed_at="2026-01-01T12:00:00Z",
                         fetcher=lambda *_: [make_raw_repo()])
            cli.refresh_known(path, fetcher=lambda _: [dict(make_raw_repo(), private=True)])
            conn = storage.connect(path)
            try:
                self.assertEqual(storage.fetch_feed_candidates(conn, "2026-01-01"), [])
                self.assertEqual(storage.list_known_repo_ids(conn), [101])
            finally:
                conn.close()

    def test_idempotent_replay_and_star_history_and_rename(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            batch_day1 = [make_raw_repo(repo_id=1, full_name="org/old-name", html_url="https://github.com/org/old-name", stars=100)]
            cli.run_once(
                db_path=db_path,
                run_id="run-1",
                observed_at="2026-12-28T12:00:00Z",
                fetcher=lambda _q, _l: batch_day1,
            )
            # Replay the exact same run_id: should not duplicate anything
            cli.run_once(
                db_path=db_path,
                run_id="run-1",
                observed_at="2026-12-28T12:00:00Z",
                fetcher=lambda _q, _l: batch_day1,
            )

            # Second run: stars increased and repo renamed
            batch_day2 = [
                make_raw_repo(
                    repo_id=1,
                    full_name="org/new-name",
                    html_url="https://github.com/org/new-name",
                    stars=125,
                )
            ]
            cli.run_once(
                db_path=db_path,
                run_id="run-2",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=lambda _q, _l: batch_day2,
            )

            conn = storage.connect(db_path)
            try:
                repos = conn.execute("SELECT * FROM repositories").fetchall()
                runs = conn.execute("SELECT * FROM runs ORDER BY observed_at").fetchall()
                snaps = conn.execute(
                    "SELECT stars FROM snapshots WHERE repo_id = 1 ORDER BY rowid"
                ).fetchall()
            finally:
                conn.close()

            self.assertEqual(len(repos), 1)
            self.assertEqual(repos[0]["full_name"], "org/new-name")
            self.assertEqual(len(runs), 2)
            self.assertEqual([s["stars"] for s in snaps], [100, 125])

    def test_network_error_preserves_existing_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            cli.run_once(
                db_path=db_path,
                run_id="run-initial",
                observed_at="2026-12-28T12:00:00Z",
                fetcher=lambda _q, _l: [make_raw_repo(repo_id=7, stars=50)],
            )

            stderr_buf = io.StringIO()
            with mock.patch(
                "atlas.cli.search_repositories",
                side_effect=VoyagerError("API недоступен"),
            ):
                with redirect_stderr(stderr_buf):
                    exit_code = cli.main(["--db", str(db_path)])

            self.assertEqual(exit_code, 1)
            self.assertIn("API недоступен", stderr_buf.getvalue())

            conn = storage.connect(db_path)
            try:
                count = conn.execute("SELECT COUNT(*) FROM repositories").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(count, 1)

    def test_sanitizes_control_characters_in_output(self) -> None:
        cleaned = cli.sanitize_text("Hello\x1b[31m\nWorld\t!")
        self.assertEqual(cleaned, "Hello [31m World !")


if __name__ == "__main__":
    unittest.main()
