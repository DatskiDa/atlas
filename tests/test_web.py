"""Autonomous tests for Atlas Stage 6 FastAPI web interface and JSON API."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    from fastapi.testclient import TestClient
    from atlas.web import create_app
    HAS_FASTAPI = True
except ImportError:
    HAS_FASTAPI = False

from atlas import discovery, security, storage


def _make_raw(
    repo_id: int,
    full_name: str,
    stars: int,
    *,
    description: str = "Synthetic AI project",
    language: str = "Python",
    commit_sha: str | None = None,
) -> dict[str, object]:
    item: dict[str, object] = {
        "id": repo_id,
        "private": False,
        "visibility": "public",
        "full_name": full_name,
        "html_url": f"https://github.com/{full_name}",
        "description": description,
        "stargazers_count": stars,
        "pushed_at": "2026-12-29T08:00:00Z",
        "created_at": "2026-12-10T08:00:00Z",
        "language": language,
        "topics": ["ai", "cli"],
        "license": {"spdx_id": "MIT"},
    }
    if commit_sha is not None:
        item["commit_sha"] = commit_sha
    return item


@unittest.skipUnless(HAS_FASTAPI, "FastAPI/httpx not installed")
class TestStage6Web(unittest.TestCase):
    def test_catalog_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "catalog.db"
            self._seed_db(db)
            with TestClient(create_app(db)) as client:
                url = "/api/catalog/page?size=1"
                first = client.post(url).json()
                self.assertEqual((first["total"], first["pages"]), (2, 2))
                self.assertIn("org/self-hosted-app", first["html"])
                self.assertNotIn("org/alpha-ai", first["html"])
                last = client.post(url + "&page=99").json()
                self.assertEqual(last["page"], 2)
                self.assertIn("org/alpha-ai", last["html"])
                self.assertNotIn("<script>alert(1)</script>", last["html"])
                self.assertIn("org/alpha-ai", client.post(url + "&sort=delta").json()["html"])
                for query in ("&language=Python", "&q=alpha", "&category=ai"):
                    result = client.post(url + query).json()
                    self.assertEqual(result["total"], 1)
                    self.assertIn("org/alpha-ai", result["html"])
                self.assertEqual(client.post(url, json=[]).json()["total"], 0)
                self.assertEqual(client.post(url, json=[1, 1]).json()["total"], 1)
                for invalid in ("&page=0", "&sort=bad", "&page=-1"):
                    self.assertEqual(client.post(url + invalid).status_code, 422)
                self.assertEqual(client.post("/api/catalog/page?size=101").status_code, 422)

    def test_catalog_excludes_before_count_and_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "catalog.db"
            self._seed_db(db)
            conn = storage.connect(db)
            try:
                def report(key, status, scope="requirements.txt"):
                    security.save_security_report(conn, security.SecurityReport(
                        key, 1, "a" * 40, "dependencies", "2026-12-29T14:00:00Z",
                        scope, status, key,
                    ))

                report("blocked", "critical")
                report("other", "no_findings", "other.txt")
                report("failed", "error")
                rows, total, page, pages = storage.catalog_page(conn, sort="delta", size=1)
                self.assertEqual((total, page, pages), (1, 1, 1))
                self.assertEqual(rows[0]["repo_id"], 2)
                self.assertEqual(storage.catalog_counts(conn)[0], 1)
                report("cleared", "no_findings")
                self.assertEqual(storage.catalog_counts(conn)[0], 2)
                self.assertEqual(storage.catalog_page(conn, sort="delta", size=1)[0][0]["repo_id"], 1)
            finally:
                conn.close()

    def test_catalog_ties_and_literal_unicode_search(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "catalog.db"
            self._seed_db(db)
            conn = storage.connect(db)
            try:
                conn.execute("UPDATE snapshots SET stars=10")
                conn.execute("UPDATE snapshots SET observed_description='Пример_100%' WHERE repo_id=2")
                for page in (1, 2):
                    rows, total, _, _ = storage.catalog_page(conn, size=1, page=page)
                    self.assertEqual(total, 2)
                    self.assertEqual([r["repo_id"] for r in rows], [page])
                for query in ("ПРИМЕР", "%", "_100%", "пример_100%"):
                    rows = storage.catalog_page(conn, query=query, size=1)[0]
                    self.assertEqual([r["repo_id"] for r in rows], [2])
            finally:
                conn.close()

    def test_monitor_growth_and_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "catalog.db"
            self._seed_db(db)
            with TestClient(create_app(db)) as client:
                self.assertIn("Atlas Monitor", client.get("/monitor").text)
                data = client.get("/api/monitor").json()
                self.assertEqual(data, client.get("/api/status").json())
                self.assertEqual(data["growth"][-1], {
                    "day": "2026-12-29", "added": 1, "updated": 1, "total": 2,
                })
                self.assertIsNone(data["success_pct"])

    def test_chart_leaves_missing_days_open(self):
        from atlas.web import _render_sparkline
        chart = _render_sparkline([
            {"obs_day": "2026-12-01", "stars": 1},
            {"obs_day": "2026-12-02", "stars": 2},
            {"obs_day": "2026-12-05", "stars": 8},
        ])
        self.assertEqual(chart.count("<polyline"), 2)
        self.assertEqual(chart.count("<circle"), 3)

    def test_isolated_demo(self):
        from atlas.demo import export_snapshot, seed

        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp) / "original.db"
            self._seed_db(original)
            snapshot = Path(tmp) / "demo.json"
            export_snapshot(original, snapshot)
            self.assertNotIn("web-day1", snapshot.read_text(encoding="utf8"))
            db = Path(tmp) / "demo.db"
            seed(db, snapshot)
            with TestClient(create_app(db, public_demo=True)) as client:
                self.assertIn("Демоверсия", client.get("/").text)
                self.assertEqual(client.get("/api/projects").json()["total"], 2)
                self.assertEqual(client.post("/api/projects/1/translate").status_code, 403)
                self.assertEqual(client.get("/api/status").json()["totals"]["security_reports"], 0)

    def test_static_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            with TestClient(create_app(Path(tmp) / "atlas.db")) as client:
                for name in ("atlas.css", "theme-init.js", "theme.js", "catalog.js", "project.js"):
                    response = client.get("/static/" + name)
                    self.assertEqual(response.status_code, 200, name)
                    self.assertTrue(response.content)

    def _seed_db(self, db_path: Path) -> None:
        sha_v1 = "a" * 40
        # Day 1
        discovery.discover_repositories(
            db_path=db_path,
            profiles=discovery.resolve_profiles(["ai-fresh"]),
            as_of=date(2026, 12, 28),
            run_id="web-day1",
            observed_at="2026-12-28T12:00:00Z",
            fetcher=lambda _q, _l, _s: [
                _make_raw(1, "org/alpha-ai", 100, description="Safe <script>alert(1)</script> tool", commit_sha=sha_v1),
            ],
        )
        # Day 2
        discovery.discover_repositories(
            db_path=db_path,
            profiles=discovery.resolve_profiles(["ai-fresh", "open-alternatives"]),
            as_of=date(2026, 12, 29),
            run_id="web-day2",
            observed_at="2026-12-29T12:00:00Z",
            fetcher=lambda q, _l, _s: (
                [_make_raw(2, "org/self-hosted-app", 240, language="Rust")]
                if "self-hosted" in q
                else [_make_raw(1, "org/alpha-ai", 145, description="Safe <script>alert(1)</script> tool", commit_sha=sha_v1)]
            ),
        )
        conn = storage.connect(db_path)
        try:
            security.save_security_report(
                conn,
                security.SecurityReport(
                    report_id="rep-web-1",
                    repo_id=1,
                    version_ref=sha_v1,
                    check_kind="dependencies",
                    checked_at="2026-12-29T12:10:00Z",
                    scope="requirements.txt",
                    status="no_findings",
                    summary="OSV: совпадений нет",
                ),
            )
        finally:
            conn.close()

    def test_failed_check_wins_over_success_in_catalog_and_feed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "atlas.db"
            self._seed_db(db)
            conn = storage.connect(db)
            try:
                security.save_security_report(conn, security.SecurityReport(
                    "failed", 1, "a" * 40, "dependencies", "2026-12-29T13:00:00Z",
                    "package.json", "error", "недоступно",
                ))
            finally:
                conn.close()
            with TestClient(create_app(db)) as client:
                projects = client.get("/api/projects").json()["projects"]
                self.assertEqual(next(p for p in projects if p["repo_id"] == 1)["security_level"], "error")
                self.assertEqual(client.get("/api/feed").json()["growing"][0]["security_level"], "error")
                self.assertEqual(client.get("/api/projects/1").json()["security_level"], "error")
                page = client.get("/").text
                self.assertIn("Ошибка проверки", page)
                self.assertNotIn("OSV: чисто", page)

    def test_index_escapes_xss_and_renders_sections(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            self._seed_db(db_path)
            client = TestClient(create_app(db_path))

            resp = client.get("/")
            self.assertEqual(resp.status_code, 200)
            html_body = resp.text
            self.assertIn("org/alpha-ai", html_body)
            self.assertIn("org/self-hosted-app", html_body)
            self.assertIn("Новые находки", html_body)
            self.assertIn("Растущие проекты", html_body)
            # Untrusted script tag must be escaped
            self.assertNotIn("<script>alert(1)</script>", html_body)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html_body)

    def test_api_feed_projects_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            self._seed_db(db_path)
            client = TestClient(create_app(db_path))

            dates_resp = client.get("/api/dates")
            self.assertEqual(dates_resp.status_code, 200)
            self.assertEqual(dates_resp.json()["dates"], ["2026-12-29", "2026-12-28"])

            feed_resp = client.get("/api/feed?date=2026-12-29")
            self.assertEqual(feed_resp.status_code, 200)
            payload = feed_resp.json()
            self.assertEqual([i["repo_id"] for i in payload["new_finds"]], [2])
            self.assertEqual([i["repo_id"] for i in payload["growing"]], [1])

            bad_date = client.get("/api/feed?date=not-a-date")
            self.assertEqual(bad_date.status_code, 400)

            proj_resp = client.get("/api/projects?language=Rust&category=alternatives")
            self.assertEqual(proj_resp.status_code, 200)
            self.assertEqual(proj_resp.json()["total"], 1)
            self.assertEqual(proj_resp.json()["projects"][0]["full_name"], "org/self-hosted-app")

    def test_project_detail_page_and_404(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            self._seed_db(db_path)
            client = TestClient(create_app(db_path))

            page = client.get("/project/1")
            self.assertEqual(page.status_code, 200)
            self.assertIn("org/alpha-ai", page.text)
            self.assertIn("requirements.txt", page.text)
            self.assertIn("polyline", page.text)  # 2 days -> sparkline rendered

            api_detail = client.get("/api/projects/1")
            self.assertEqual(api_detail.status_code, 200)
            self.assertEqual(len(api_detail.json()["history"]), 2)
            self.assertEqual(len(api_detail.json()["security_reports"]), 1)

            missing = client.get("/project/999999")
            self.assertEqual(missing.status_code, 404)

    def test_status_page_and_description_cleaner(self) -> None:
        from atlas.web import clean_display_description

        cleaned = clean_display_description(
            "Fast AI clipping 🚀✨. Sponsored by Zernio: https://zernio.link/demo",
            max_len=140,
        )
        self.assertEqual(cleaned, "Fast AI clipping.")
        self.assertNotIn("Sponsored by", cleaned)
        self.assertNotIn("🚀", cleaned)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            self._seed_db(db_path)
            client = TestClient(create_app(db_path))

            st_page = client.get("/status")
            self.assertEqual(st_page.status_code, 200)
            self.assertIn("Статус базы SQLite", st_page.text)
            self.assertIn("web-day2", st_page.text)

            st_api = client.get("/api/status")
            self.assertEqual(st_api.status_code, 200)
            data = st_api.json()
            self.assertEqual(data["totals"]["public_repositories"], 2)
            self.assertEqual(data["totals"]["runs"], 2)

    def test_translate_endpoint_caches_in_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            self._seed_db(db_path)
            calls: list[str] = []

            def fake_translator(text: str) -> str:
                calls.append(text)
                return "Переведённое описание проекта"

            client = TestClient(create_app(db_path, translator=fake_translator))

            first = client.post("/api/projects/2/translate")
            self.assertEqual(first.status_code, 200)
            self.assertEqual(first.json()["description_ru"], "Переведённое описание проекта")
            self.assertFalse(first.json()["cached"])
            self.assertEqual(len(calls), 1)

            second = client.post("/api/projects/2/translate")
            self.assertEqual(second.status_code, 200)
            self.assertEqual(second.json()["description_ru"], "Переведённое описание проекта")
            self.assertTrue(second.json()["cached"])
            self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
