"""Portable public preview. No credentials or access to the collector database."""

import json
import os
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from atlas import storage
from compass.validation import ValidatedRepository


def export_snapshot(source: Path, output: Path):
    """Allowlist public catalog fields, with no reports, local logs or run IDs."""
    with closing(storage.connect(source)) as conn:
        conn.execute("BEGIN")
        visible = {r["repo_id"] for r in storage.fetch_catalog(conn)}
        rows = conn.execute("""
            SELECT s.repo_id, s.observed_full_name AS full_name, s.observed_url AS html_url,
                   s.observed_description AS description, s.stars, s.pushed_at,
                   m.language, m.topics, m.created_at, m.license_spdx, m.category,
                   u.observed_at
            FROM daily_snapshots s JOIN runs u USING (run_id)
            JOIN public_repositories p USING (repo_id)
            LEFT JOIN repository_metadata m USING (repo_id)
            WHERE s.obs_day >= date((SELECT max(observed_at) FROM runs), '-6 days')
            ORDER BY u.observed_at, s.repo_id
        """)
        data = [dict(r) for r in rows if r["repo_id"] in visible
                and r["html_url"] == "https://github.com/" + (r["full_name"] or "")]
    if not data:
        raise ValueError("Empty public snapshot")
    output.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf8")


def seed(db: Path, source: Path):
    batches = {}
    for row in json.loads(source.read_text(encoding="utf8")):
        batches.setdefault(row.pop("observed_at"), []).append(row)
    with closing(storage.connect(db)) as conn:
        storage.init_db(conn)
        for i, (stamp, rows) in enumerate(sorted(batches.items())):
            metadata = {}
            records = []
            for row in rows:
                metadata[row["repo_id"]] = (row.pop("category"), "demo")
                row["topics"] = tuple(json.loads(row["topics"] or "[]"))
                records.append(ValidatedRepository(**row))
            storage.save_run(conn, f"demo-{i}", stamp, "demo", records, [],
                             discovery_meta=metadata)


def main():
    import uvicorn
    from atlas.web import create_app

    with TemporaryDirectory() as folder:
        db = Path(folder) / "preview.db"
        seed(db, Path("demo.json"))
        uvicorn.run(create_app(db, public_demo=True), host="0.0.0.0",
                    port=int(os.getenv("PORT", "8000")), limit_concurrency=24)


if __name__ == "__main__":
    main()
