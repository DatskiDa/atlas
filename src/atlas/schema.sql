PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS repositories (
    repo_id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    html_url TEXT NOT NULL,
    description TEXT
);

CREATE TABLE IF NOT EXISTS repository_metadata (
    repo_id INTEGER PRIMARY KEY REFERENCES repositories(repo_id),
    language TEXT,
    topics TEXT,
    created_at TEXT,
    license_spdx TEXT,
    category TEXT,
    discovery_profile TEXT,
    description_ru TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    observed_at TEXT NOT NULL,
    query TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    rejected INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshots (
    repo_id INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    stars INTEGER NOT NULL,
    pushed_at TEXT,
    commit_sha TEXT,
    observed_full_name TEXT,
    observed_url TEXT,
    observed_description TEXT,
    PRIMARY KEY (repo_id, run_id),
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_runs_observed_at ON runs(observed_at);

CREATE TABLE IF NOT EXISTS security_reports (
    report_id TEXT PRIMARY KEY,
    repo_id INTEGER NOT NULL,
    version_ref TEXT NOT NULL,
    check_kind TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    scope TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id)
);

CREATE INDEX IF NOT EXISTS idx_security_reports_repo_version
    ON security_reports(repo_id, version_ref);

CREATE TABLE IF NOT EXISTS public_repositories (
    repo_id INTEGER PRIMARY KEY REFERENCES repositories(repo_id)
);

CREATE TABLE IF NOT EXISTS validation_errors (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    record_index INTEGER NOT NULL CHECK (record_index >= 0),
    field_name TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (run_id, record_index)
);

CREATE TABLE IF NOT EXISTS ingestion_errors (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    repo_id INTEGER NOT NULL REFERENCES repositories(repo_id),
    attempted INTEGER NOT NULL CHECK (attempted IN (0, 1)),
    http_status INTEGER,
    reason TEXT NOT NULL,
    PRIMARY KEY (run_id, repo_id)
);

-- One observation per repository and UTC day. Resolve equal timestamps by run ID.
CREATE VIEW IF NOT EXISTS daily_snapshots AS
WITH ranked AS (
    SELECT s.repo_id, s.run_id, substr(u.observed_at, 1, 10) AS obs_day,
           ROW_NUMBER() OVER (
               PARTITION BY substr(u.observed_at, 1, 10), s.repo_id
               ORDER BY u.observed_at DESC, s.run_id DESC
           ) AS rn
    FROM runs AS u
    JOIN snapshots AS s ON s.run_id = u.run_id
)
SELECT ranked.obs_day, s.*
FROM ranked
JOIN snapshots AS s USING (repo_id, run_id)
WHERE ranked.rn = 1;

CREATE INDEX IF NOT EXISTS idx_runs_day
    ON runs(substr(observed_at, 1, 10), observed_at, run_id);
CREATE INDEX IF NOT EXISTS idx_snapshots_run ON snapshots(run_id, repo_id);

CREATE TABLE IF NOT EXISTS feed_editions (
    feed_date TEXT PRIMARY KEY NOT NULL,
    published_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS feed_items (
    feed_date TEXT NOT NULL REFERENCES feed_editions(feed_date),
    position INTEGER NOT NULL,
    repo_id INTEGER NOT NULL,
    run_id TEXT NOT NULL,
    section TEXT NOT NULL CHECK (section IN ('new', 'growing')),
    stars_delta INTEGER,
    selection_reason TEXT NOT NULL,
    PRIMARY KEY (feed_date, position),
    UNIQUE (feed_date, repo_id),
    FOREIGN KEY (repo_id, run_id) REFERENCES snapshots(repo_id, run_id)
);

CREATE TABLE IF NOT EXISTS daily_attempts (
    id INTEGER PRIMARY KEY,
    started_at TEXT NOT NULL,
    duration_ms INTEGER,
    exit_code INTEGER,
    stage TEXT NOT NULL,
    quotas TEXT NOT NULL DEFAULT '{}'
);
