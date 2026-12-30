"""Daily collection for the Windows scheduler."""

import argparse
import logging
from contextlib import closing
from pathlib import Path

from atlas import cli, storage


def collect(db: Path, per_profile: int, refresh_limit: int) -> int:
    day = cli.utc_now_iso()[:10]
    if db.is_file():
        with closing(storage.connect(db)) as conn:
            storage.init_db(conn)
            if conn.execute("SELECT 1 FROM feed_editions WHERE feed_date = ?", (day,)).fetchone():
                logging.info("Already published for %s", day)
                return 0
    logging.info("Discovery for %s", day)
    args = ["--db", str(db)]
    code = cli.main([*args, "--discover", "--per-profile", str(per_profile)])
    if code:
        return code
    if cli.utc_now_iso()[:10] != day:
        logging.error("UTC day changed during discovery")
        return 1

    result = cli.refresh_known(db, daily_limit=refresh_limit)
    logging.info("Refresh %s accepted=%s failures=%s rejected=%s", result.run_id,
                 result.accepted, len(result.failures), len(result.rejections))
    if result.rejections or any(not error.unavailable for error in result.failures):
        return 2
    if cli.utc_now_iso()[:10] != day:
        logging.error("UTC day changed during refresh")
        return 1
    return cli.main([*args, "--publish-feed", day])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--per-profile", type=int, default=10)
    parser.add_argument("--refresh-limit", type=int, default=40)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        code = collect(args.db, args.per_profile, args.refresh_limit)
    except Exception:
        logging.exception("Daily collection failed")
        return 1
    logging.info("Daily collection exit code %s", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
