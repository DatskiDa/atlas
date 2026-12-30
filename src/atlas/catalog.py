"""Fill the public catalog in bounded, resumable pages."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic

from atlas import discovery, storage
from voyager.github import VoyagerError, search_repositories

PLAN = {
    "ai": (300, "topic:artificial-intelligence"),
    "python": (150, "language:python topic:cli"),
    "data": (150, "topic:data-engineering"),
    "devtools": (100, "topic:developer-tools"),
    "automation": (100, "topic:automation"),
    "alternatives": (100, "topic:self-hosted"),
    "security": (50, "topic:siem"),
    "databases": (50, "topic:database"),
}


def counts(db):
    with closing(storage.connect(db)) as conn:
        storage.init_db(conn)
        return dict(conn.execute("""
            SELECT category, COUNT(*) FROM public_repositories
            LEFT JOIN repository_metadata USING (repo_id) GROUP BY category
        """))


def fill(db, plan=PLAN, search=search_repositories):
    start = monotonic()
    before = counts(db)
    total = sum(before.values())
    target = sum(size for size, _ in plan.values())
    day = datetime.now(timezone.utc).date()
    for category, (size, terms) in plan.items():
        missing = min(size - before.get(category, 0), target - total)
        name = "catalog-" + category
        profile = discovery.DiscoveryProfile(
            name, category, name, tuple(terms.split()), max_stars=None,
            pushed_within_days=180, limit=100,
        )
        for page in range(1, 11):
            if missing <= 0:
                break
            rows = search(discovery.build_query(profile, day), 100, sort="stars", page=page)
            if not rows:
                break
            result = discovery.discover_repositories(
                db, profiles=[profile], as_of=day, new_limit=missing,
                fetcher=lambda *_: rows,
            )
            missing -= result.newly_discovered
            total += result.newly_discovered
            print(f"{category} page={page} fetched={len(rows)} added={result.newly_discovered} "
                  f"invalid={len(result.rejections)} noise={len(result.filtered_noise)} "
                  f"total={total} elapsed={monotonic()-start:.1f}s", flush=True)
            if len(rows) < 100:
                break
    return sum(counts(db).values()) >= target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/atlas.db"))
    args = parser.parse_args()
    try:
        return 0 if fill(args.db) else 2
    except VoyagerError as error:
        print(f"Stopped: {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
