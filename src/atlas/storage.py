"""SQLite storage layer for Atlas."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Iterable

from atlas.security import SecurityReport, insert_report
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
        for column in ("observed_full_name", "observed_url", "observed_description", "commit_sha"):
            if column not in columns:
                conn.execute(f"ALTER TABLE snapshots ADD COLUMN {column} TEXT")
        if "observed_url" not in columns:
            conn.execute("""
                UPDATE snapshots SET observed_url = 'https://github.com/' || observed_full_name
                WHERE observed_full_name IS NOT NULL
            """)
        meta_columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(repository_metadata)").fetchall()
        }
        if "description_ru" not in meta_columns:
            conn.execute("ALTER TABLE repository_metadata ADD COLUMN description_ru TEXT")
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
    report: SecurityReport | None = None,
    discovery_meta: dict[int, tuple[str, str]] | None = None,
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
            category, profile_name = (
                discovery_meta.get(repo.repo_id, (None, None))
                if discovery_meta
                else (None, None)
            )
            topics_json = json.dumps(list(repo.topics), ensure_ascii=False) if repo.topics else None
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
            if any(
                val is not None
                for val in (
                    repo.language,
                    topics_json,
                    repo.created_at,
                    repo.license_spdx,
                    category,
                    profile_name,
                )
            ):
                conn.execute(
                    """
                    INSERT INTO repository_metadata (
                        repo_id, language, topics, created_at, license_spdx, category, discovery_profile
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(repo_id) DO UPDATE SET
                        language = COALESCE(excluded.language, repository_metadata.language),
                        topics = COALESCE(excluded.topics, repository_metadata.topics),
                        created_at = COALESCE(excluded.created_at, repository_metadata.created_at),
                        license_spdx = COALESCE(excluded.license_spdx, repository_metadata.license_spdx),
                        category = COALESCE(excluded.category, repository_metadata.category),
                        discovery_profile = COALESCE(excluded.discovery_profile, repository_metadata.discovery_profile)
                    """,
                    (
                        repo.repo_id,
                        repo.language,
                        topics_json,
                        repo.created_at,
                        repo.license_spdx,
                        category,
                        profile_name,
                    ),
                )
            conn.execute(
                """
                INSERT INTO snapshots (repo_id, run_id, stars, pushed_at, observed_full_name,
                                       observed_url, observed_description, commit_sha)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (repo.repo_id, run_id, repo.stars, repo.pushed_at, repo.full_name,
                 repo.html_url, repo.description, repo.commit_sha),
            )

        conn.executemany(
            "INSERT OR IGNORE INTO public_repositories VALUES (?)",
            [(repo.repo_id,) for repo in records_list],
        )
        conn.executemany(
            "DELETE FROM public_repositories WHERE repo_id = ?",
            [(repo_id,) for repo_id in hidden_ids],
        )
        if report is not None:
            if not any((r.repo_id, r.commit_sha) == (report.repo_id, report.version_ref)
                       for r in records_list):
                raise ValueError("Security report does not match the snapshot")
            insert_report(conn, report)
    return True


def daily_refresh_ids(conn: sqlite3.Connection, day: str, limit: int) -> list[int]:
    """Rotate public projects, skipping those already observed today."""
    if limit < 1:
        raise ValueError("Expected a positive refresh limit")
    rows = conn.execute(
        """
        SELECT p.repo_id
        FROM public_repositories AS p
        LEFT JOIN snapshots AS s USING (repo_id)
        LEFT JOIN runs AS u USING (run_id)
        GROUP BY p.repo_id
        HAVING COALESCE(MAX(u.observed_at), '') < ?
        ORDER BY MAX(u.observed_at), p.repo_id
        LIMIT ?
        """,
        (day, limit),
    )
    return [row["repo_id"] for row in rows]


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
        WITH paired AS (
            SELECT repo_id,
                   MAX(CASE WHEN obs_day = :target_date THEN run_id END) AS today_id,
                   MAX(CASE WHEN obs_day < :target_date THEN run_id END) AS prev_id
            FROM daily_snapshots
            WHERE obs_day IN (:target_date, date(:target_date, '-1 day'))
            GROUP BY repo_id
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
        FROM paired AS r
        LEFT JOIN snapshots AS t ON t.repo_id = r.repo_id AND t.run_id = r.today_id
        LEFT JOIN snapshots AS p ON p.repo_id = r.repo_id AND p.run_id = r.prev_id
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
        WITH first_seen AS (
            SELECT
                s.repo_id,
                MIN(substr(u.observed_at, 1, 10)) AS first_seen_day
            FROM snapshots AS s
            JOIN runs AS u ON u.run_id = s.run_id
            GROUP BY s.repo_id
        ),
        day_today AS (
            SELECT * FROM daily_snapshots WHERE obs_day = :target_date
        ),
        day_prev AS (
            SELECT * FROM daily_snapshots WHERE obs_day = date(:target_date, '-1 day')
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
            t.pushed_at, t.commit_sha,
            t.run_id,
            fs.first_seen_day,
            m.language,
            m.category,
            m.license_spdx,
            m.created_at,
            m.topics,
            m.description_ru
        FROM day_today AS t
        JOIN public_repositories AS pub ON pub.repo_id = t.repo_id
        JOIN repositories AS r ON r.repo_id = t.repo_id
        JOIN first_seen AS fs ON fs.repo_id = t.repo_id
        LEFT JOIN repository_metadata AS m ON m.repo_id = r.repo_id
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
        FROM feed_items
        WHERE feed_date < :feed_date
          AND feed_date >= date(:feed_date, :window)
        """,
        {"feed_date": feed_date, "window": f"-{cooldown_days} day"},
    ).fetchall()
    return {int(row["repo_id"]) for row in rows}


def fetch_edition(conn: sqlite3.Connection, day: str) -> list[sqlite3.Row] | None:
    """None means unpublished. An edition may have no visible items."""
    if not conn.execute("SELECT 1 FROM feed_editions WHERE feed_date = ?", (day,)).fetchone():
        return None
    return conn.execute(
        """
        SELECT i.repo_id, i.run_id, i.section, i.stars_delta, i.selection_reason,
               s.observed_full_name AS full_name, s.observed_url AS html_url,
               s.observed_description AS description, s.stars, s.pushed_at, s.commit_sha,
               m.language, m.category, m.license_spdx, m.created_at, m.topics, m.description_ru
        FROM feed_items AS i
        JOIN snapshots AS s USING (repo_id, run_id)
        JOIN public_repositories USING (repo_id)
        LEFT JOIN repository_metadata AS m USING (repo_id)
        WHERE i.feed_date = ?
        ORDER BY i.position
        """, (day,),
    ).fetchall()


def fetch_run_items(conn: sqlite3.Connection, run_id: str) -> list[dict[str, object]]:
    """Return repositories and snapshot metrics for a specific run."""
    rows = conn.execute(
        """
        SELECT
            r.repo_id,
            s.observed_full_name AS full_name,
            s.observed_url AS html_url,
            s.observed_description AS description,
            m.language,
            m.topics,
            m.created_at,
            m.license_spdx,
            m.category,
            m.discovery_profile,
            s.stars,
            s.pushed_at, s.commit_sha,
            u.observed_at
        FROM snapshots AS s
        JOIN repositories AS r ON r.repo_id = s.repo_id
        LEFT JOIN repository_metadata AS m ON m.repo_id = r.repo_id
        JOIN runs AS u ON u.run_id = s.run_id
        WHERE s.run_id = ?
        ORDER BY s.stars DESC, r.repo_id ASC
        """,
        (run_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def list_available_dates(conn: sqlite3.Connection) -> list[str]:
    """Return distinct UTC observation dates present in SQLite, newest first."""
    rows = conn.execute(
        "SELECT DISTINCT obs_day FROM daily_snapshots ORDER BY obs_day DESC"
    ).fetchall()
    return [str(row["obs_day"]) for row in rows]


# Rank only keys, not descriptions. Match daily_snapshots' run_id tie-breaker.
_CATALOG = """
WITH ranked AS (
    SELECT s.repo_id, s.run_id, substr(u.observed_at, 1, 10) AS last_day,
           substr(MIN(u.observed_at) OVER (PARTITION BY s.repo_id), 1, 10) AS first_seen_day,
           ROW_NUMBER() OVER (
               PARTITION BY s.repo_id ORDER BY u.observed_at DESC, s.run_id DESC
           ) AS rn
    FROM snapshots s JOIN runs u USING (run_id)
    JOIN public_repositories USING (repo_id)
),
visible AS (
    SELECT s.repo_id, s.observed_full_name AS full_name, s.observed_url AS html_url,
           s.observed_description AS description, s.stars, s.pushed_at, s.commit_sha,
           r.last_day, r.first_seen_day, m.language, m.topics, m.created_at,
           m.license_spdx, m.category, m.discovery_profile, m.description_ru
    FROM ranked r JOIN snapshots s USING (repo_id, run_id)
    LEFT JOIN repository_metadata m USING (repo_id)
    WHERE r.rn = 1 AND s.observed_url IS NOT NULL AND s.observed_full_name IS NOT NULL
      -- Match security._summarize: only a completed clean check of the same
      -- version, kind and scope can supersede a critical finding.
      AND NOT EXISTS (
          SELECT 1 FROM security_reports bad
          WHERE bad.repo_id = s.repo_id AND bad.version_ref = s.commit_sha
            AND length(s.commit_sha) = 40 AND s.commit_sha NOT GLOB '*[^0-9a-f]*'
            AND bad.status = 'critical'
            AND NOT EXISTS (
                SELECT 1 FROM security_reports clean
                WHERE clean.repo_id = bad.repo_id AND clean.version_ref = bad.version_ref
                  AND clean.check_kind = bad.check_kind AND clean.scope = bad.scope
                  AND clean.status = 'no_findings'
                  AND (clean.checked_at, clean.rowid) > (bad.checked_at, bad.rowid)
            )
      )
)
"""

_CATALOG_ROWS = """
SELECT v.*, v.stars - (
    SELECT old.stars FROM snapshots old JOIN runs u USING (run_id)
    WHERE old.repo_id = v.repo_id
      AND substr(u.observed_at, 1, 10) = date(v.last_day, '-1 day')
    ORDER BY u.observed_at DESC, old.run_id DESC LIMIT 1
) AS stars_delta
FROM visible v
"""

_CATALOG_ORDER = {
    "default": "stars DESC, repo_id",
    "stars": "stars DESC, repo_id",
    "created": "created_at DESC, stars DESC, repo_id",
    "delta": "stars_delta DESC, stars DESC, repo_id",
}


def catalog_counts(conn: sqlite3.Connection) -> tuple[int, dict[str, int], dict[str, int]]:
    """Return sidebar totals without transferring project records."""
    categories: dict[str, int] = {}
    languages: dict[str, int] = {}
    total = 0
    for category, language, count in conn.execute(
        _CATALOG + "SELECT category, language, COUNT(*) FROM visible GROUP BY category, language"
    ):
        total += count
        if category:
            categories[category] = categories.get(category, 0) + count
        if language:
            languages[language] = languages.get(language, 0) + count
    return total, categories, languages


def catalog_page(
    conn: sqlite3.Connection, *, query: str | None = None, category: str | None = None,
    language: str | None = None, saved_ids: list[int] | None = None,
    sort: str = "default", page: int = 1, size: int | None = None,
) -> tuple[list[dict[str, object]], int, int, int]:
    """Filter before counting and paging. size=None is the full export."""
    if page < 1 or (size is not None and not 1 <= size <= 100):
        raise ValueError("Invalid catalog page")
    # SQLite lower() only handles ASCII. Keep Unicode and literal %/_ searches.
    conn.create_function("atlas_lower", 1, str.lower, deterministic=True)
    filters = []
    args = []
    for column, value in (("category", category), ("language", language)):
        if value and value.strip():
            filters.append(f"atlas_lower(coalesce({column}, '')) = ?")
            args.append(value.strip().lower())
    if query and query.strip():
        filters.append("""instr(atlas_lower(full_name || ' ' || coalesce(description, '')
            || ' ' || coalesce(topics, '') || ' ' || coalesce(language, '')
            || ' ' || coalesce(category, '')), ?) > 0""")
        args.append(query.strip().lower())
    if saved_ids is not None:
        filters.append("repo_id IN (SELECT value FROM json_each(?))")
        args.append(json.dumps(saved_ids))
    where = " WHERE " + " AND ".join(filters) if filters else ""
    sql = _CATALOG + _CATALOG_ROWS + where + " ORDER BY " + _CATALOG_ORDER[sort]
    if size is None:
        rows = [dict(row) for row in conn.execute(sql, args)]
        return rows, len(rows), 1, 1

    total = conn.execute(_CATALOG + "SELECT COUNT(*) FROM visible" + where, args).fetchone()[0]
    pages = max(1, (total + size - 1) // size)
    page = min(page, pages)
    cursor = conn.execute(sql + " LIMIT ? OFFSET ?", [*args, size, (page - 1) * size])
    return [dict(row) for row in cursor], total, page, pages


def fetch_catalog(
    conn: sqlite3.Connection, *, query: str | None = None,
    category: str | None = None, language: str | None = None,
) -> list[dict[str, object]]:
    return catalog_page(conn, query=query, category=category, language=language)[0]


def fetch_project_detail(conn: sqlite3.Connection, repo_id: int) -> dict[str, object] | None:
    """Return full read-only detail, daily star history, and security reports for a public repo."""
    latest = conn.execute(
        """
        WITH latest_day AS (
            SELECT repo_id, MAX(obs_day) AS last_day, MIN(obs_day) AS first_seen_day
            FROM daily_snapshots
            WHERE repo_id = ?
            GROUP BY repo_id
        )
        SELECT
            r.repo_id,
            s.observed_full_name AS full_name,
            s.observed_url AS html_url,
            s.observed_description AS description,
            s.stars,
            s.pushed_at,
            s.commit_sha,
            ld.last_day,
            ld.first_seen_day,
            m.language,
            m.topics,
            m.created_at,
            m.license_spdx,
            m.category,
            m.discovery_profile,
            m.description_ru
        FROM latest_day AS ld
        JOIN daily_snapshots AS s
            ON s.repo_id = ld.repo_id AND s.obs_day = ld.last_day
        JOIN public_repositories AS pub ON pub.repo_id = ld.repo_id
        JOIN repositories AS r ON r.repo_id = ld.repo_id
        LEFT JOIN repository_metadata AS m ON m.repo_id = ld.repo_id
        """,
        (repo_id,),
    ).fetchone()
    if latest is None:
        return None

    history_rows = conn.execute(
        """
        SELECT obs_day, stars, pushed_at, observed_full_name
        FROM daily_snapshots
        WHERE repo_id = ?
        ORDER BY obs_day ASC
        """,
        (repo_id,),
    ).fetchall()

    report_rows = conn.execute(
        """
        SELECT report_id, version_ref, check_kind, checked_at, scope, status, summary
        FROM security_reports
        WHERE repo_id = ?
        ORDER BY checked_at DESC
        """,
        (repo_id,),
    ).fetchall()

    detail = dict(latest)
    detail["history"] = [dict(r) for r in history_rows]
    detail["security_reports"] = [dict(r) for r in report_rows]
    return detail


def save_description_translation(
    conn: sqlite3.Connection,
    repo_id: int,
    description_ru: str,
) -> None:
    """Cache a Russian translation of a repository description in repository_metadata."""
    with conn:
        conn.execute(
            """
            INSERT INTO repository_metadata (repo_id, description_ru)
            VALUES (?, ?)
            ON CONFLICT(repo_id) DO UPDATE SET
                description_ru = excluded.description_ru
            """,
            (repo_id, description_ru),
        )


def monitor_stats(conn: sqlite3.Connection) -> dict[str, object]:
    """Aggregate distinct projects by UTC day, including historical snapshots."""
    today, fresh, latest = conn.execute("""
        SELECT date('now'), COUNT(DISTINCT CASE WHEN u.observed_at >= date('now')
            AND u.observed_at < date('now', '+1 day') AND p.repo_id IS NOT NULL THEN s.repo_id END),
            MAX(u.observed_at)
        FROM snapshots s JOIN runs u USING(run_id)
        LEFT JOIN public_repositories p USING(repo_id)
    """).fetchone()
    growth = [dict(row) for row in conn.execute("""
        WITH days AS (
            SELECT DISTINCT repo_id, substr(observed_at, 1, 10) AS day
            FROM snapshots JOIN runs USING(run_id)
        ), seen AS (
            SELECT day, day = MIN(day) OVER (PARTITION BY repo_id) AS first_day FROM days
        )
        SELECT day, SUM(first_day) AS added, COUNT(*) - SUM(first_day) AS updated,
               SUM(SUM(first_day)) OVER (ORDER BY day) AS total
        FROM seen GROUP BY day ORDER BY day DESC LIMIT 30
    """)]
    attempts = []
    quotas = {}
    for row in conn.execute("""
        SELECT *, (exit_code IS NULL AND datetime(started_at, '+2 hours') < datetime('now'))
            AS overdue FROM daily_attempts ORDER BY id DESC LIMIT 30
    """):
        item = dict(row)
        for name, values in json.loads(item.pop("quotas")).items():
            quotas.setdefault(name, values)
        attempts.append(item)
    finished = [a for a in attempts if a["exit_code"] is not None or a["overdue"]]
    successes = sum(a["exit_code"] == 0 for a in finished)
    return {"day": today, "fresh": fresh, "latest_snapshot": latest,
            "growth": growth[::-1], "attempts": attempts, "quotas": quotas,
            "finished": len(finished), "successes": successes,
            "success_pct": round(successes * 100 / len(finished), 1) if finished else None}


def fetch_system_status(conn: sqlite3.Connection) -> dict[str, object]:
    """Return read-only operational telemetry for the Atlas SQLite database."""
    repos_count = conn.execute("SELECT COUNT(*) FROM repositories").fetchone()[0]
    public_count = conn.execute("SELECT COUNT(*) FROM public_repositories").fetchone()[0]
    snapshots_count = conn.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    runs_count = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    reports_count = conn.execute("SELECT COUNT(*) FROM security_reports").fetchone()[0]
    latest_obs = conn.execute("SELECT MAX(observed_at) FROM runs").fetchone()[0]

    recent_runs = [
        dict(r)
        for r in conn.execute(
            """
            SELECT run_id, observed_at, query, accepted, rejected
            FROM runs
            ORDER BY observed_at DESC, run_id DESC
            LIMIT 15
            """
        ).fetchall()
    ]

    ingestion_errs = [
        dict(r)
        for r in conn.execute(
            """
            SELECT u.observed_at, e.run_id, e.repo_id, e.attempted, e.http_status, e.reason
            FROM ingestion_errors AS e
            JOIN runs AS u USING (run_id)
            ORDER BY u.observed_at DESC, e.repo_id ASC
            LIMIT 15
            """
        ).fetchall()
    ]

    validation_errs = [
        dict(r)
        for r in conn.execute(
            """
            SELECT u.observed_at, v.run_id, v.record_index, v.field_name, v.reason
            FROM validation_errors AS v
            JOIN runs AS u USING (run_id)
            ORDER BY u.observed_at DESC, v.record_index ASC
            LIMIT 15
            """
        ).fetchall()
    ]

    sec_breakdown = {
        str(r["status"]): int(r["cnt"])
        for r in conn.execute(
            "SELECT status, COUNT(*) AS cnt FROM security_reports GROUP BY status"
        ).fetchall()
    }

    return {
        "totals": {
            "repositories": int(repos_count),
            "public_repositories": int(public_count),
            "snapshots": int(snapshots_count),
            "runs": int(runs_count),
            "security_reports": int(reports_count),
            "latest_observed_at": latest_obs,
        },
        "security_breakdown": sec_breakdown,
        "recent_runs": recent_runs,
        "recent_ingestion_errors": ingestion_errs,
        "recent_validation_errors": validation_errs,
    }
