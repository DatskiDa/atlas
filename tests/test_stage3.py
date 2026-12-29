"""Autonomous Stage 3 tests: reliability, retries, rate limits, and Compass explanations."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from atlas import cli, storage
from compass.validation import validate_batch
from voyager import github


class _FakeResponse:
    def __init__(self, payload: object, status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _make_http_error(code: int, reason: str, headers: dict[str, str] | None = None) -> urllib.error.HTTPError:
    hdrs = Message()
    for key, value in (headers or {}).items():
        hdrs[key] = value
    return urllib.error.HTTPError(
        url="https://api.github.com/search/repositories",
        code=code,
        msg=reason,
        hdrs=hdrs,
        fp=io.BytesIO(b"{}"),
    )


class TestVoyagerReliability(unittest.TestCase):
    def test_transient_failure_does_not_hide_a_project_or_stop_the_batch(self) -> None:
        failures = []
        responses = [github.VoyagerTimeoutError("timeout"), {"id": 2}]
        with mock.patch.object(github, "fetch_repository_by_id", side_effect=responses):
            items = github.fetch_repositories_by_ids([1, 2], on_failure=failures.append)
        self.assertEqual(items, [{"id": 2}])
        self.assertEqual(failures, [github.FetchFailure(1, "timeout")])

    def test_authentication_error_stops_requests(self) -> None:
        failures = []
        with mock.patch.object(github, "fetch_repository_by_id",
                               side_effect=github.VoyagerHTTPError(401)) as request:
            items = github.fetch_repositories_by_ids([1, 2], on_failure=failures.append)
        request.assert_called_once()
        self.assertEqual(items, [])
        self.assertEqual(failures[0].status, 401)
        self.assertFalse(failures[1].attempted)

    def test_unexpected_repository_id_is_not_saved(self) -> None:
        failures = []
        with mock.patch.object(github, "fetch_repository_by_id", return_value={"id": 3}):
            items = github.fetch_repositories_by_ids([1], on_failure=failures.append)
        self.assertEqual(items, [])
        self.assertEqual(failures[0].repo_id, 1)

    def test_forbidden_with_remaining_quota_is_not_a_rate_limit(self) -> None:
        err = _make_http_error(403, "Forbidden", {"X-RateLimit-Remaining": "42"})
        with mock.patch("urllib.request.urlopen", side_effect=err) as request:
            with self.assertRaises(github.VoyagerHTTPError) as caught:
                github._get_json(github.GITHUB_SEARCH_URL)
        self.assertEqual(caught.exception.status, 403)
        request.assert_called_once()

    def test_secondary_limit_in_response_message(self) -> None:
        err = urllib.error.HTTPError(
            github.GITHUB_SEARCH_URL, 403, "Forbidden", Message(),
            io.BytesIO(b'{"message":"You have exceeded a secondary rate limit."}'),
        )
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(github.VoyagerRateLimitError):
                github._get_json(github.GITHUB_SEARCH_URL)

    def test_distinguishes_timeout_error_after_retries(self) -> None:
        sleeps: list[float] = []
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaises(github.VoyagerTimeoutError):
                github._get_json(
                    "https://api.github.com/search/repositories?q=ai",
                    max_retries=2,
                    backoff_seconds=0.5,
                    sleeper=sleeps.append,
                )
        self.assertEqual(sleeps, [0.5, 1.0])

    def test_retries_on_transient_502_then_succeeds(self) -> None:
        sleeps: list[float] = []
        responses = [
            _make_http_error(502, "Bad Gateway"),
            _FakeResponse({"items": [{"id": 1}]}),
        ]
        with mock.patch("urllib.request.urlopen", side_effect=responses):
            payload = github._get_json(
                "https://api.github.com/search/repositories?q=ai",
                max_retries=2,
                backoff_seconds=0.25,
                sleeper=sleeps.append,
            )
        self.assertEqual(payload, {"items": [{"id": 1}]})
        self.assertEqual(sleeps, [0.25])

    def test_distinguishes_rate_limit_429_and_does_not_retry(self) -> None:
        sleeps: list[float] = []
        err = _make_http_error(429, "Too Many Requests", {"Retry-After": "45"})
        with mock.patch("urllib.request.urlopen", side_effect=err) as urlopen_mock:
            with self.assertRaises(github.VoyagerRateLimitError) as ctx:
                github._get_json(
                    "https://api.github.com/search/repositories?q=ai",
                    max_retries=2,
                    sleeper=sleeps.append,
                )
        self.assertEqual(ctx.exception.retry_after, 45.0)
        self.assertEqual(urlopen_mock.call_count, 1)
        self.assertEqual(sleeps, [])

    def test_distinguishes_rate_limit_403_with_remaining_zero(self) -> None:
        err = _make_http_error(403, "Forbidden", {"X-RateLimit-Remaining": "0"})
        with mock.patch("urllib.request.urlopen", side_effect=err):
            with self.assertRaises(github.VoyagerRateLimitError):
                github._get_json("https://api.github.com/search/repositories?q=ai", max_retries=1)

    def test_optional_github_token_header(self) -> None:
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "test-token-123"}, clear=False):
            headers = github._build_headers()
        self.assertEqual(headers.get("Authorization"), "Bearer test-token-123")


class TestCompassAndRecovery(unittest.TestCase):
    def test_formats_per_record_rejection_reasons(self) -> None:
        raw = [
            {
                "id": 10,
                "private": False,
                "full_name": "org/good",
                "html_url": "https://github.com/org/good",
                "description": "Valid",
                "stargazers_count": 5,
                "pushed_at": "2026-12-29T10:00:00Z",
            },
            {
                "id": -1,
                "private": False,
                "full_name": "org/bad",
                "html_url": "https://github.com/org/bad",
                "description": None,
                "stargazers_count": 5,
                "pushed_at": None,
            },
        ]
        result = validate_batch(raw)
        output = cli.format_output(
            items=[
                {
                    "full_name": result.accepted[0].full_name,
                    "description": result.accepted[0].description,
                    "stars": result.accepted[0].stars,
                    "pushed_at": result.accepted[0].pushed_at,
                    "html_url": result.accepted[0].html_url,
                }
            ],
            observed_at="2026-12-29T12:00:00Z",
            query=github.DEFAULT_QUERY,
            rejected_count=len(result.rejected),
            rejected_records=result.rejected,
        )
        self.assertIn("Причины отклонения Compass:", output)
        self.assertIn("запись #1 [id]: must be a positive integer", output)

    def test_recovery_after_failure_produces_no_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "atlas.db"
            batch = [
                {
                    "id": 77,
                    "private": False,
                    "full_name": "org/resilient",
                    "html_url": "https://github.com/org/resilient",
                    "description": "Resilient tool",
                    "stargazers_count": 12,
                    "pushed_at": "2026-12-29T09:00:00Z",
                }
            ]

            # First attempt fails with timeout
            with self.assertRaises(github.VoyagerTimeoutError):
                cli.run_once(
                    db_path=db_path,
                    run_id="run-recover",
                    observed_at="2026-12-29T12:00:00Z",
                    fetcher=lambda _q, _l: (_ for _ in ()).throw(
                        github.VoyagerTimeoutError("timeout")
                    ),
                )

            # Retry with the same run_id succeeds; repeating it again stays idempotent
            cli.run_once(
                db_path=db_path,
                run_id="run-recover",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=lambda _q, _l: batch,
            )
            cli.run_once(
                db_path=db_path,
                run_id="run-recover",
                observed_at="2026-12-29T12:00:00Z",
                fetcher=lambda _q, _l: batch,
            )

            conn = storage.connect(db_path)
            try:
                runs_count = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
                snaps_count = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
            finally:
                conn.close()

            self.assertEqual(runs_count, 1)
            self.assertEqual(snaps_count, 1)


if __name__ == "__main__":
    unittest.main()
