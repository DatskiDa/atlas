"""Daily collection for the Windows scheduler."""

import argparse
import logging
import json
import time
from voyager.github import quota_observer
from contextlib import closing
from pathlib import Path

from atlas import cli, storage


def collect(db: Path, per_profile: int, refresh_limit: int = 0, *, on_stage=None) -> int:
    if refresh_limit < 0:
        raise ValueError("Negative refresh limit")
    day = cli.utc_now_iso()[:10]
    if db.is_file():
        with closing(storage.connect(db)) as conn:
            storage.init_db(conn)
            if conn.execute("SELECT 1 FROM feed_editions WHERE feed_date = ?", (day,)).fetchone():
                logging.info("Already published for %s", day)
                return 0
    if on_stage:
        on_stage("discovery")
    logging.info("Discovery for %s", day)
    args = ["--db", str(db)]
    code = cli.main([*args, "--discover", "--per-profile", str(per_profile)])
    if code:
        return code
    if cli.utc_now_iso()[:10] != day:
        logging.error("UTC day changed during discovery")
        return 1

    if on_stage:
        on_stage("refresh")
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
    if on_stage:
        on_stage("publish")
    return cli.main([*args, "--publish-feed", day])


def monitored_collect(db: Path, per_profile: int, refresh_limit: int) -> int:
    """Record one scheduler attempt across all batches, excluding no-op wakeups."""
    with closing(storage.connect(db)) as conn:
        storage.init_db(conn)
        attempt = None
        quotas = {}
        start = time.monotonic()

        def stage(name):
            nonlocal attempt
            with conn:
                if attempt is None:
                    attempt = conn.execute(
                        "INSERT INTO daily_attempts(started_at, stage) VALUES (?, ?)",
                        (cli.utc_now_iso(), name),
                    ).lastrowid
                else:
                    conn.execute("UPDATE daily_attempts SET stage=? WHERE id=?", (name, attempt))

        code = 1
        token = quota_observer.set(quotas.__setitem__)
        try:
            code = collect(db, per_profile, refresh_limit, on_stage=stage)
            return code
        finally:
            quota_observer.reset(token)
            if attempt is not None:
                with conn:
                    conn.execute(
                        "UPDATE daily_attempts SET duration_ms=?, exit_code=?, quotas=? WHERE id=?",
                        (round((time.monotonic() - start) * 1000), code, json.dumps(quotas), attempt),
                    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--per-profile", type=int, default=10)
    parser.add_argument("--refresh-limit", type=int, default=0, help="0 refreshes all public projects")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        code = monitored_collect(args.db, args.per_profile, args.refresh_limit)
    except Exception:
        logging.exception("Daily collection failed")
        return 1
    logging.info("Daily collection exit code %s", code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
