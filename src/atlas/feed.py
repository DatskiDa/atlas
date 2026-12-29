"""Daily feed selection logic for Atlas Stage 4."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from atlas import security, storage

DEFAULT_SECURITY_STATUS = security.UNVERIFIED_LABEL


@dataclass(frozen=True)
class FeedItem:
    """A single repository selected for the daily feed with an explicit reason."""

    repo_id: int
    full_name: str
    html_url: str
    description: str | None
    stars: int
    stars_delta: int | None
    pushed_at: str | None
    section: str
    selection_reason: str
    security_status: str = DEFAULT_SECURITY_STATUS


@dataclass(frozen=True)
class DailyFeed:
    """Separated daily feed sections: new finds and growing projects."""

    target_date: str
    new_finds: list[FeedItem]
    growing: list[FeedItem]


def build_daily_feed(
    conn: sqlite3.Connection,
    target_date: str,
    new_limit: int = 5,
    growing_limit: int = 5,
    cooldown_days: int = 7,
) -> DailyFeed:
    """Select separate lists of new finds and growing projects for target_date.

    - Excludes repositories shown within the previous `cooldown_days`.
    - New finds: repositories first discovered on `target_date`.
    - Growing: previously known repositories with positive 24h star delta.
    """
    candidates = storage.fetch_feed_candidates(conn, target_date)
    recently_shown = storage.fetch_recent_exposed_ids(
        conn,
        feed_date=target_date,
        cooldown_days=cooldown_days,
    )

    eligible = []
    security_labels: dict[int, str] = {}
    for c in candidates:
        repo_id = int(c["repo_id"])
        if repo_id in recently_shown:
            continue
        version_ref = c["pushed_at"] if isinstance(c["pushed_at"], str) else None
        sec_label, excluded = security.get_version_security_status(conn, repo_id, version_ref)
        if excluded:
            continue
        security_labels[repo_id] = sec_label
        eligible.append(c)

    new_candidates = [c for c in eligible if c["first_seen_day"] == target_date]
    new_candidates.sort(key=lambda c: (-int(c["stars_today"]), int(c["repo_id"])))

    new_finds: list[FeedItem] = []
    new_ids: set[int] = set()
    for c in new_candidates[:new_limit]:
        repo_id = int(c["repo_id"])
        stars = int(c["stars_today"])
        new_ids.add(repo_id)
        new_finds.append(
            FeedItem(
                repo_id=repo_id,
                full_name=str(c["full_name"]),
                html_url=str(c["html_url"]),
                description=c["description"] if isinstance(c["description"], str) else None,
                stars=stars,
                stars_delta=None,
                pushed_at=c["pushed_at"] if isinstance(c["pushed_at"], str) else None,
                section="new",
                selection_reason=f"Новая находка: впервые обнаружен {target_date} ({stars} звёзд)",
                security_status=security_labels[repo_id],
            )
        )

    growing_candidates = [
        c
        for c in eligible
        if int(c["repo_id"]) not in new_ids
        and c["stars_delta"] is not None
        and int(c["stars_delta"]) > 0
    ]
    growing_candidates.sort(
        key=lambda c: (-int(c["stars_delta"]), int(c["stars_today"]), int(c["repo_id"]))
    )

    growing: list[FeedItem] = []
    for c in growing_candidates[:growing_limit]:
        repo_id = int(c["repo_id"])
        stars = int(c["stars_today"])
        prev_stars = int(c["stars_prev_day"])
        delta = int(c["stars_delta"])
        growing.append(
            FeedItem(
                repo_id=repo_id,
                full_name=str(c["full_name"]),
                html_url=str(c["html_url"]),
                description=c["description"] if isinstance(c["description"], str) else None,
                stars=stars,
                stars_delta=delta,
                pushed_at=c["pushed_at"] if isinstance(c["pushed_at"], str) else None,
                section="growing",
                selection_reason=f"Рост за сутки: +{delta} звёзд (с {prev_stars} до {stars})",
                security_status=security_labels[repo_id],
            )
        )

    return DailyFeed(target_date=target_date, new_finds=new_finds, growing=growing)


def publish_daily_feed(
    conn: sqlite3.Connection, target_date: str, cooldown_days: int = 7
) -> DailyFeed:
    """Register a local publication, never a preview, for the cooldown."""
    daily = build_daily_feed(conn, target_date, cooldown_days=cooldown_days)
    exposures = [(item.repo_id, item.section) for item in daily.new_finds + daily.growing]
    storage.record_feed_exposures(conn, feed_date=target_date, entries=exposures)
    return daily
