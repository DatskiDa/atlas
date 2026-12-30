"""Daily collection for the Windows scheduler."""

import argparse
import logging
from contextlib import closing
from pathlib import Path

from atlas import cli, storage


def collect(db: Path, per_profile: int, refresh_limit: int = 0) -> int:
    if refresh_limit < 0:
        raise ValueError("Negative refresh limit")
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

    processed = 0
    while True:
        batch = min(100, refresh_limit - processed) if refresh_limit else 100
        result = cli.refresh_known(db, daily_limit=batch)
        processed += result.accepted + len(result.failures)
        logging.info("Refresh %s accepted=%s failures=%s rejected=%s processed=%s", result.run_id,
                     result.accepted, len(result.failures), len(result.rejections), processed)
        if result.rejections or any(not error.unavailable for error in result.failures):
            return 2
        if cli.utc_now_iso()[:10] != day:
            logging.error("UTC day changed during refresh")
            return 1
        if refresh_limit and processed >= refresh_limit:
            break
        if not result.accepted and not result.failures:
            break
    return cli.main([*args, "--publish-feed", day])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--per-profile", type=int, default=10)
    parser.add_argument("--refresh-limit", type=int, default=0, help="0 refreshes all public projects")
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
