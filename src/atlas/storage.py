"""SQLite storage layer for Atlas."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

from compass.validation import RejectedRecord, ValidatedRepository
from voyager.github import FetchFailure

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(db_path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection with foreign keys enabled."""
    path = Path(db_path)
    if str(db_path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    """Create tables if they do not exist and apply lightweight schema migrations."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with conn:
        conn.executescript(schema_sql)
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(snapshots)").fetchall()
        }
        for column in ("observed_full_name", "observed_url", "observed_description"):
            if column not in columns:
                conn.execute(f"ALTER TABLE snapshots ADD COLUMN {column} TEXT")
        if "observed_url" not in columns:
            conn.execute("""
                UPDATE snapshots SET observed_url = 'https://github.com/' || observed_full_name
                WHERE observed_full_name IS NOT NULL
            """)
    conn.execute("PRAGMA foreign_keys = ON;")


def save_run(
    conn: sqlite3.Connection,
    run_id: str,
    observed_at: str,
    query: str,
    records: Iterable[ValidatedRepository],
    rejections: list[RejectedRecord],
    hidden_ids: Iterable[int] = (),
    failures: Iterable[FetchFailure] = (),
) -> bool:
    """Persist a run, repositories, and snapshots in a single transaction.

    Returns True if a new run was inserted, or False if run_id already existed
    (idempotent replay of the same batch).
    """
    records_list = list(records)
    with conn:
        existing = conn.execute(
            "SELECT 1 FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if existing is not None:
            return False

        conn.execute(
            """
            INSERT INTO runs (run_id, observed_at, query, accepted, rejected)
            VALUES (?, ?, ?, ?, ?)
            """,
            (run_id, observed_at, query, len(records_list), len(rejections)),
        )

        conn.executemany(
            "INSERT INTO validation_errors (run_id, record_index, field_name, reason) "
            "VALUES (?, ?, ?, ?)",
            [(run_id, r.index, r.field, r.reason) for r in rejections],
        )

        conn.executemany(
            "INSERT INTO ingestion_errors (run_id, repo_id, attempted, http_status, reason) "
            "VALUES (?, ?, ?, ?, ?)",
            [(run_id, f.repo_id, f.attempted, f.status, f.reason) for f in failures],
        )
        for repo in records_list:
            conn.execute(
                """
                INSERT INTO repositories (repo_id, full_name, html_url, description)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(repo_id) DO UPDATE SET
                    full_name = excluded.full_name,
                    html_url = excluded.html_url,
                    description = excluded.description
                """,
                (repo.repo_id, repo.full_name, repo.html_url, repo.description),
            )
            conn.execute(
                """
                INSERT INTO snapshots (repo_id, run_id, stars, pushed_at, observed_full_name,
                                       observed_url, observed_description)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (repo.repo_id, run_id, repo.stars, repo.pushed_at, repo.full_name,
                 repo.html_url, repo.description),
            )

        conn.executemany(
            "INSERT OR IGNORE INTO public_repositories VALUES (?)",
            [(repo.repo_id,) for repo in records_list],
        )
        conn.executemany(
            "DELETE FROM public_repositories WHERE repo_id = ?",
            [(repo_id,) for repo_id in hidden_ids],
        )
    return True


def list_known_repo_ids(conn: sqlite3.Connection) -> list[int]:
    """Return all repository IDs currently stored in the database."""
    rows = conn.execute("SELECT repo_id FROM repositories ORDER BY repo_id ASC").fetchall()
    return [int(row["repo_id"]) for row in rows]


def fetch_daily_history(
    conn: sqlite3.Connection,
    target_date: str,
) -> list[dict[str, object]]:
    """Compare the latest UTC snapshots of target_date and the previous UTC calendar day.

    Returns rows with star deltas, missing-day status, and rename detection.
    """
    rows = conn.execute(
        """
        WITH daily_ranked AS (
            SELECT
                s.repo_id,
                s.stars,
                s.pushed_at,
                s.observed_full_name, s.observed_url, s.observed_description,
                u.observed_at,
                substr(u.observed_at, 1, 10) AS obs_day,
                ROW_NUMBER() OVER (
                    PARTITION BY s.repo_id, substr(u.observed_at, 1, 10)
                    ORDER BY u.observed_at DESC, s.run_id DESC
                ) AS rn
            FROM snapshots AS s
            JOIN runs AS u ON u.run_id = s.run_id
            JOIN repositories AS r ON r.repo_id = s.repo_id
        ),
        day_today AS (
            SELECT * FROM daily_ranked
            WHERE rn = 1 AND obs_day = :target_date
        ),
        day_prev AS (
            SELECT * FROM daily_ranked
            WHERE rn = 1 AND obs_day = date(:target_date, '-1 day')
        )
        SELECT
            r.repo_id,
            COALESCE(t.observed_full_name, p.observed_full_name, 'ID ' || r.repo_id) AS full_name,
            COALESCE(t.observed_url, p.observed_url) AS html_url,
            CASE WHEN t.repo_id IS NULL THEN p.observed_description
                 ELSE t.observed_description END AS description,
            t.stars AS stars_today,
            p.stars AS stars_prev_day,
            CASE
                WHEN t.stars IS NOT NULL AND p.stars IS NOT NULL
                THEN t.stars - p.stars
                ELSE NULL
            END AS stars_delta,
            p.observed_full_name AS prev_full_name,
            t.observed_full_name AS today_full_name,
            CASE
                WHEN t.observed_full_name IS NOT NULL
                 AND p.observed_full_name IS NOT NULL
                 AND t.observed_full_name != p.observed_full_name
                THEN 1
                ELSE 0
            END AS renamed,
            CASE
                WHEN t.repo_id IS NOT NULL AND p.repo_id IS NOT NULL THEN 'ok'
                WHEN t.repo_id IS NOT NULL AND p.repo_id IS NULL THEN 'missing_previous_day'
                ELSE 'missing_target_day'
            END AS status
        FROM repositories AS r
        LEFT JOIN day_today AS t ON t.repo_id = r.repo_id
        LEFT JOIN day_prev AS p ON p.repo_id = r.repo_id
        WHERE t.repo_id IS NOT NULL OR p.repo_id IS NOT NULL
        ORDER BY
            CASE WHEN stars_delta IS NULL THEN 1 ELSE 0 END ASC,
            stars_delta DESC,
            r.repo_id ASC
        """,
        {"target_date": target_date},
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_feed_candidates(
    conn: sqlite3.Connection,
    target_date: str,
) -> list[dict[str, object]]:
    """Return repositories observed on target_date with first-seen day and 24h star delta."""
    rows = conn.execute(
        """
        WITH daily_ranked AS (
            SELECT
                s.repo_id,
                s.stars,
                s.pushed_at,
                s.observed_full_name, s.observed_url, s.observed_description,
                u.observed_at,
                substr(u.observed_at, 1, 10) AS obs_day,
                ROW_NUMBER() OVER (
                    PARTITION BY s.repo_id, substr(u.observed_at, 1, 10)
                    ORDER BY u.observed_at DESC, s.run_id DESC
                ) AS rn
            FROM snapshots AS s
            JOIN runs AS u ON u.run_id = s.run_id
            JOIN repositories AS r ON r.repo_id = s.repo_id
        ),
        first_seen AS (
            SELECT
                s.repo_id,
                MIN(substr(u.observed_at, 1, 10)) AS first_seen_day
            FROM snapshots AS s
            JOIN runs AS u ON u.run_id = s.run_id
            GROUP BY s.repo_id
        ),
        day_today AS (
            SELECT * FROM daily_ranked
            WHERE rn = 1 AND obs_day = :target_date
        ),
        day_prev AS (
            SELECT * FROM daily_ranked
            WHERE rn = 1 AND obs_day = date(:target_date, '-1 day')
        )
        SELECT
            r.repo_id,
            t.observed_full_name AS full_name,
            t.observed_url AS html_url,
            t.observed_description AS description,
            t.stars AS stars_today,
            p.stars AS stars_prev_day,
            CASE
                WHEN p.stars IS NOT NULL THEN t.stars - p.stars
                ELSE NULL
            END AS stars_delta,
            t.pushed_at,
            fs.first_seen_day
        FROM day_today AS t
        JOIN public_repositories AS pub ON pub.repo_id = t.repo_id
        JOIN repositories AS r ON r.repo_id = t.repo_id
        JOIN first_seen AS fs ON fs.repo_id = t.repo_id
        LEFT JOIN day_prev AS p ON p.repo_id = t.repo_id
        WHERE t.observed_url IS NOT NULL AND t.observed_full_name IS NOT NULL
        ORDER BY r.repo_id ASC
        """,
        {"target_date": target_date},
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_recent_exposed_ids(
    conn: sqlite3.Connection,
    feed_date: str,
    cooldown_days: int = 7,
) -> set[int]:
    """Return repo_ids already shown in the feed within the previous cooldown_days."""
    if cooldown_days <= 0:
        return set()
    rows = conn.execute(
        """
        SELECT DISTINCT repo_id
        FROM feed_exposures
        WHERE feed_date < :feed_date
          AND feed_date >= date(:feed_date, :window)
        """,
        {"feed_date": feed_date, "window": f"-{cooldown_days} day"},
    ).fetchall()
    return {int(row["repo_id"]) for row in rows}


def record_feed_exposures(
    conn: sqlite3.Connection,
    feed_date: str,
    entries: Iterable[tuple[int, str]],
) -> None:
    """Persist (repo_id, section) pairs shown on feed_date to limit repeat appearances."""
    with conn:
        for repo_id, section in entries:
            conn.execute(
                """
                INSERT OR IGNORE INTO feed_exposures (repo_id, feed_date, section)
                VALUES (?, ?, ?)
                """,
                (repo_id, feed_date, section),
            )


def fetch_run_items(conn: sqlite3.Connection, run_id: str) -> list[dict[str, object]]:
    """Return repositories and snapshot metrics for a specific run."""
    rows = conn.execute(
        """
        SELECT
            r.repo_id,
            s.observed_full_name AS full_name,
            s.observed_url AS html_url,
            s.observed_description AS description,
            s.stars,
            s.pushed_at,
            u.observed_at
        FROM snapshots AS s
        JOIN repositories AS r ON r.repo_id = s.repo_id
        JOIN runs AS u ON u.run_id = s.run_id
        WHERE s.run_id = ?
        ORDER BY s.stars DESC, r.repo_id ASC
        """,
        (run_id,),
    ).fetchall()
    return [dict(row) for row in rows]
