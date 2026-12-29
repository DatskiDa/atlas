PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS repositories (
    repo_id INTEGER PRIMARY KEY,
    full_name TEXT NOT NULL,
    html_url TEXT NOT NULL,
    description TEXT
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
    observed_full_name TEXT,
    PRIMARY KEY (repo_id, run_id),
    FOREIGN KEY (repo_id) REFERENCES repositories(repo_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_runs_observed_at ON runs(observed_at);
