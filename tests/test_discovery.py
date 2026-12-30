"""Autonomous tests for Discovery Engine and extended repository metadata."""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from atlas import catalog, cli, discovery, storage
from compass.validation import validate_batch
from voyager.github import VoyagerRateLimitError


def make_raw_repo(
    repo_id: int,
    full_name: str,
    stars: int,
    *,
    language: str | None = "Python",
    topics: list[str] | None = None,
    created_at: str | None = "2026-12-01T10:00:00Z",
    pushed_at: str | None = "2026-12-28T10:00:00Z",
    license_obj: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "id": repo_id,
        "private": False,
        "visibility": "public",
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "description": f"Synthetic tool {repo_id}",
        "stargazers_count": stars,
        "pushed_at": pushed_at,
        "created_at": created_at,
        "language": language,
        "topics": topics if topics is not None else ["Artificial-Intelligence", "cli", "cli"],
        "license": license_obj if license_obj is not None else {"spdx_id": "MIT"},
    }


class CatalogTests(unittest.TestCase):
    def test_resume_after_limit_and_skip_filled_catalog(self):
        plan = {"data": (101, "topic:data-engineering")}
        rows = [make_raw_repo(i, f"org/tool-{i}", 20) for i in range(1, 103)]
        search = mock.Mock(side_effect=[rows[:100], VoyagerRateLimitError("limit")])
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            db = Path(tmp) / "catalog.db"
            with self.assertRaises(VoyagerRateLimitError):
                catalog.fill(db, plan, search)
            self.assertEqual(catalog.counts(db), {"data": 100})
            search = mock.Mock(side_effect=[rows[:100], rows[99:]])
            self.assertTrue(catalog.fill(db, plan, search))
            self.assertEqual([c.kwargs["page"] for c in search.call_args_list], [1, 2])
            self.assertEqual(catalog.counts(db), {"data": 101})
            self.assertTrue(catalog.fill(db, plan, search))
            self.assertEqual(search.call_count, 2)

    def test_search_page_bounds(self):
        with mock.patch("voyager.github._get_json", return_value={"items": []}) as request:
            discovery.search_repositories(limit=100, page=10)
            self.assertIn("page=10", request.call_args.args[0])
            for page in (0, 11):
                with self.assertRaises(ValueError):
                    discovery.search_repositories(limit=100, page=page)
            request.assert_called_once()


class TestDiscoveryQueriesAndMetadata(unittest.TestCase):
    def test_build_query_includes_public_window_and_stars(self) -> None:
        fresh = discovery.PROFILE_MAP["ai-fresh"]
        query = discovery.build_query(fresh, date(2026, 12, 29))
        self.assertIn("topic:artificial-intelligence", query)
        self.assertIn("is:public archived:false fork:false", query)
        self.assertIn("stars:10..2000", query)
        self.assertIn("created:>=2026-11-14", query)

        rising = discovery.PROFILE_MAP["ai-rising"]
        rising_query = discovery.build_query(rising, date(2026, 12, 29))
        self.assertIn("stars:50..5000", rising_query)
        self.assertIn("pushed:>=2026-12-15", rising_query)

    def test_resolve_profiles_and_validation(self) -> None:
        selected = discovery.resolve_profiles(["ai-fresh", "ai-fresh", "python-tools"], per_profile=5)
        self.assertEqual([p.name for p in selected], ["ai-fresh", "python-tools"])
        self.assertEqual([p.limit for p in selected], [5, 5])

        with self.assertRaises(ValueError):
            discovery.resolve_profiles(["nonexistent"])
        with self.assertRaises(ValueError):
            discovery.resolve_profiles(["ai-fresh"], per_profile=0)

    def test_compass_normalizes_extended_metadata(self) -> None:
        raw = [
            make_raw_repo(
                10,
                "org/meta-ok",
                42,
                language="  Rust ",
                topics=["AI", "ai", "  Agent "],
                license_obj={"spdx_id": "NOASSERTION"},
            ),
            make_raw_repo(11, "org/bad-topics", 10, topics=["ok", 123]),  # type: ignore[list-item]
        ]
        result = validate_batch(raw)
        self.assertEqual(len(result.accepted), 1)
        self.assertEqual(len(result.rejected), 1)
        self.assertEqual(result.rejected[0].field, "topics")

        rec = result.accepted[0]
        self.assertEqual(rec.language, "Rust")
        self.assertEqual(rec.topics, ("ai", "agent"))
        self.assertEqual(rec.created_at, "2026-12-01T10:00:00Z")
        self.assertIsNone(rec.license_spdx)


class TestDiscoveryExecution(unittest.TestCase):
    def test_deduplicates_across_profiles_and_tracks_new_vs_existing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            calls: list[tuple[str, int, str | None]] = []

            def fake_fetcher(query: str, limit: int, sort: str | None) -> list[dict[str, object]]:
                calls.append((query, limit, sort))
                if "created:>=" in query and "topic:artificial-intelligence" in query:
                    return [
                        make_raw_repo(101, "org/fresh-ai", 120),
                        make_raw_repo(102, "org/overlap-ai", 250),
                    ]
                if "pushed:>=" in query:
                    return [
                        make_raw_repo(102, "org/overlap-ai", 260),
                        make_raw_repo(103, "org/rising-ai", 600),
                    ]
                return [make_raw_repo(104, "org/py-cli", 80, language="Python")]

            res1 = discovery.discover_repositories(
                db_path=db_path,
                profiles=discovery.resolve_profiles(["ai-fresh", "ai-rising", "python-tools"]),
                as_of=date(2026, 12, 29),
                run_id="disc-1",
                observed_at="2026-12-29T10:00:00Z",
                fetcher=fake_fetcher,
            )

            self.assertEqual(len(calls), 3)
            self.assertEqual(res1.completed_profiles, ("ai-fresh", "ai-rising", "python-tools"))
            self.assertEqual(res1.failed_profiles, ())
            self.assertEqual(res1.accepted, 4)
            self.assertEqual(res1.newly_discovered, 4)
            self.assertEqual(res1.updated_existing, 0)

            conn = storage.connect(db_path)
            try:
                rows = {
                    r["repo_id"]: dict(r)
                    for r in conn.execute("SELECT * FROM repository_metadata").fetchall()
                }
            finally:
                conn.close()

            # Overlapping repo 102 keeps the first profile that discovered it (ai-fresh)
            self.assertEqual(rows[102]["category"], "ai")
            self.assertEqual(rows[102]["discovery_profile"], "ai-fresh")
            self.assertEqual(rows[104]["category"], "python")
            self.assertEqual(rows[104]["discovery_profile"], "python-tools")
            self.assertEqual(rows[101]["license_spdx"], "MIT")
            self.assertEqual(json.loads(rows[101]["topics"]), ["artificial-intelligence", "cli"])

            # Second run with same items reports updated_existing instead of newly_discovered
            res2 = discovery.discover_repositories(
                db_path=db_path,
                profiles=discovery.resolve_profiles(["ai-fresh", "ai-rising", "python-tools"]),
                as_of=date(2026, 12, 29),
                run_id="disc-2",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=fake_fetcher,
            )
            self.assertEqual(res2.newly_discovered, 0)
            self.assertEqual(res2.updated_existing, 4)

    def test_noise_filter_removes_clones_and_awesome_lists(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            def noisy_fetcher(_q: str, _l: int, _s: str | None) -> list[dict[str, object]]:
                good = make_raw_repo(401, "org/real-ai-tool", 120, language="Python")
                clone = make_raw_repo(402, "spam/clone-tool", 500, language="Python")
                clone["description"] = "espectre — adapted from a trending project"
                awesome = make_raw_repo(403, "org/Awesome-AI-Papers", 900, language=None)
                awesome["description"] = "Collect some World Models papers."
                return [good, clone, awesome]

            res = discovery.discover_repositories(
                db_path=db_path,
                profiles=discovery.resolve_profiles(["ai-fresh"]),
                as_of=date(2026, 12, 29),
                run_id="disc-noise",
                observed_at="2026-12-29T10:00:00Z",
                fetcher=noisy_fetcher,
            )

            self.assertEqual(res.accepted, 1)
            self.assertEqual(len(res.filtered_noise), 2)
            self.assertEqual({f.repo_id for f in res.filtered_noise}, {402, 403})

    def test_feed_exposes_metadata_and_filters_by_category(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"

            def multi_cat_fetcher(query: str, _l: int, _s: str | None) -> list[dict[str, object]]:
                if "topic:automation" in query:
                    return [make_raw_repo(501, "org/auto-flow", 150, language="Go")]
                return [make_raw_repo(502, "org/ai-helper", 200, language="Python")]

            discovery.discover_repositories(
                db_path=db_path,
                profiles=discovery.resolve_profiles(["ai-fresh", "automation"]),
                as_of=date(2026, 12, 29),
                run_id="disc-cat",
                observed_at="2026-12-29T10:00:00Z",
                fetcher=multi_cat_fetcher,
            )

            stdout_buf = io.StringIO()
            with redirect_stdout(stdout_buf):
                code = cli.main(["--db", str(db_path), "--feed", "2026-12-29", "--category", "automation"])

            self.assertEqual(code, 0)
            out = stdout_buf.getvalue()
            self.assertIn("org/auto-flow", out)
            self.assertIn("lang: Go | cat: automation | lic: MIT", out)
            self.assertNotIn("org/ai-helper", out)

    def test_rate_limit_stops_remaining_profiles_and_saves_completed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            call_count = 0

            def flaky_fetcher(query: str, limit: int, sort: str | None) -> list[dict[str, object]]:
                nonlocal call_count
                call_count += 1
                if call_count == 1:
                    return [make_raw_repo(201, "org/first-ok", 55)]
                raise VoyagerRateLimitError("GitHub API ограничил запросы (HTTP 429).", retry_after=30.0)

            res = discovery.discover_repositories(
                db_path=db_path,
                profiles=discovery.resolve_profiles(["ai-fresh", "ai-rising", "python-tools"]),
                as_of=date(2026, 12, 29),
                run_id="disc-partial",
                observed_at="2026-12-29T10:00:00Z",
                fetcher=flaky_fetcher,
            )

            self.assertEqual(call_count, 2)
            self.assertEqual(res.completed_profiles, ("ai-fresh",))
            self.assertEqual(len(res.failed_profiles), 2)
            self.assertTrue(res.failed_profiles[0].attempted)
            self.assertFalse(res.failed_profiles[1].attempted)
            self.assertEqual(res.accepted, 1)

            conn = storage.connect(db_path)
            try:
                known = storage.list_known_repo_ids(conn)
            finally:
                conn.close()
            self.assertEqual(known, [201])

    def test_cli_discover_output_and_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            stdout_buf = io.StringIO()
            stderr_buf = io.StringIO()

            with mock.patch(
                "atlas.discovery._default_fetcher",
                return_value=[make_raw_repo(301, "org/cli-tool", 99)],
            ):
                with redirect_stdout(stdout_buf), redirect_stderr(stderr_buf):
                    code = cli.main(
                        ["--db", str(db_path), "--discover", "--profile", "ai-fresh", "--per-profile", "3"]
                    )

            self.assertEqual(code, 0)
            out = stdout_buf.getvalue()
            self.assertIn("Discovery Engine", out)
            self.assertIn("org/cli-tool", out)
            self.assertIn("новых: 1", out)


if __name__ == "__main__":
    unittest.main()
