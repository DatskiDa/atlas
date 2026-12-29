"""Measure daily SQLite queries on 500 projects over 90 days, twice a day."""

import sqlite3
from contextlib import closing
from statistics import median
from time import perf_counter

from atlas import storage


FIXTURE = """
WITH RECURSIVE seq(i) AS (
    VALUES(1) UNION ALL SELECT i + 1 FROM seq WHERE i < 500
)
INSERT INTO repositories(repo_id, full_name, html_url)
SELECT i, 'a/' || i, 'https://github.com/a/' || i FROM seq;

INSERT INTO public_repositories SELECT repo_id FROM repositories;

WITH RECURSIVE seq(i) AS (
    VALUES(0) UNION ALL SELECT i + 1 FROM seq WHERE i < 179
)
INSERT INTO runs(run_id, observed_at, query, accepted, rejected)
SELECT i, strftime('%Y-%m-%dT%H:%M:%SZ', '2026-01-01', '+' || (i * 12) || ' hours'),
       'test', 500, 0
FROM seq;

INSERT INTO snapshots(repo_id, run_id, stars, observed_full_name, observed_url)
SELECT repo_id, run_id, repo_id + run_id, full_name, html_url
FROM repositories CROSS JOIN runs;
"""


def main() -> None:
    print("SQLite", sqlite3.sqlite_version)
    with closing(storage.connect(":memory:")) as conn:
        storage.init_db(conn)
        conn.executescript(FIXTURE)
        for fetch in (storage.fetch_daily_history, storage.fetch_feed_candidates):
            timings = []
            for _ in range(6):
                start = perf_counter()
                rows = fetch(conn, "2026-03-31")
                timings.append((perf_counter() - start) * 1000)
                if len(rows) != 500 or any(row["stars_delta"] != 2 for row in rows):
                    raise AssertionError("Unexpected daily results")
            print(f"{fetch.__name__}: {median(timings[1:]):.2f} ms (median of 5)")


if __name__ == "__main__":
    main()
