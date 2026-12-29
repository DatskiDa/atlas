"""SQLite storage layer for Atlas."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterable

from compass.validation import ValidatedRepository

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
    """Create tables if they do not exist."""
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with conn:
        conn.executescript(schema_sql)
    conn.execute("PRAGMA foreign_keys = ON;")


def save_run(
    conn: sqlite3.Connection,
    run_id: str,
    observed_at: str,
    query: str,
    records: Iterable[ValidatedRepository],
    rejected_count: int,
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
            (run_id, observed_at, query, len(records_list), rejected_count),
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
                INSERT INTO snapshots (repo_id, run_id, stars, pushed_at)
                VALUES (?, ?, ?, ?)
                """,
                (repo.repo_id, run_id, repo.stars, repo.pushed_at),
            )

    return True


def fetch_run_items(conn: sqlite3.Connection, run_id: str) -> list[dict[str, object]]:
    """Return repositories and snapshot metrics for a specific run."""
    rows = conn.execute(
        """
        SELECT
            r.repo_id,
            r.full_name,
            r.html_url,
            r.description,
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
