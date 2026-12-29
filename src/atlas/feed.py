"""Daily feed selection logic for Atlas Stage 4."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from atlas import security, storage

DEFAULT_SECURITY_STATUS = security.UNVERIFIED_LABEL


def _parse_topics(raw: object) -> tuple[str, ...]:
    if isinstance(raw, (list, tuple)):
        return tuple(str(t) for t in raw)
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            return ()
        if isinstance(loaded, list):
            return tuple(str(t) for t in loaded if isinstance(t, str))
    return ()


@dataclass(frozen=True)
class FeedItem:
    """A single repository selected for the daily feed with an explicit reason."""

    repo_id: int
    run_id: str
    full_name: str
    html_url: str
    description: str | None
    stars: int
    stars_delta: int | None
    pushed_at: str | None
    commit_sha: str | None
    section: str
    selection_reason: str
    security_status: str = DEFAULT_SECURITY_STATUS
    security_level: str = "unverified"
    language: str | None = None
    category: str | None = None
    license_spdx: str | None = None
    created_at: str | None = None
    topics: tuple[str, ...] = ()
    description_ru: str | None = None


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
    category: str | None = None,
) -> DailyFeed:
    """Select separate lists of new finds and growing projects for target_date.

    - Excludes repositories shown within the previous `cooldown_days`.
    - New finds: repositories first discovered on `target_date`.
    - Growing: previously known repositories with positive 24h star delta.
    """
    candidates = storage.fetch_feed_candidates(conn, target_date)
    if category is not None:
        candidates = [c for c in candidates if c.get("category") == category]
    recently_shown = storage.fetch_recent_exposed_ids(
        conn,
        feed_date=target_date,
        cooldown_days=cooldown_days,
    )

    candidates = [c for c in candidates if c["repo_id"] not in recently_shown]
    statuses = security.assessments(conn, [
        (int(c["repo_id"]), c["commit_sha"] if isinstance(c["commit_sha"], str) else None)
        for c in candidates
    ])
    eligible = [c for c in candidates if not statuses[int(c["repo_id"])].excluded]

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
                run_id=str(c["run_id"]),
                full_name=str(c["full_name"]),
                html_url=str(c["html_url"]),
                description=c["description"] if isinstance(c["description"], str) else None,
                stars=stars,
                stars_delta=None,
                pushed_at=c["pushed_at"] if isinstance(c["pushed_at"], str) else None,
                section="new",
                selection_reason=f"Новая находка: впервые обнаружен {target_date} ({stars} звёзд)",
                commit_sha=c["commit_sha"] if isinstance(c["commit_sha"], str) else None,
                security_status=statuses[repo_id].label,
                security_level=statuses[repo_id].level,
                language=c["language"] if isinstance(c.get("language"), str) else None,
                category=c["category"] if isinstance(c.get("category"), str) else None,
                license_spdx=c["license_spdx"] if isinstance(c.get("license_spdx"), str) else None,
                created_at=c["created_at"] if isinstance(c.get("created_at"), str) else None,
                topics=_parse_topics(c.get("topics")),
                description_ru=c["description_ru"] if isinstance(c.get("description_ru"), str) else None,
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
                run_id=str(c["run_id"]),
                full_name=str(c["full_name"]),
                html_url=str(c["html_url"]),
                description=c["description"] if isinstance(c["description"], str) else None,
                stars=stars,
                stars_delta=delta,
                pushed_at=c["pushed_at"] if isinstance(c["pushed_at"], str) else None,
                section="growing",
                selection_reason=f"Рост за сутки: +{delta} звёзд (с {prev_stars} до {stars})",
                commit_sha=c["commit_sha"] if isinstance(c["commit_sha"], str) else None,
                security_status=statuses[repo_id].label,
                security_level=statuses[repo_id].level,
                language=c["language"] if isinstance(c.get("language"), str) else None,
                category=c["category"] if isinstance(c.get("category"), str) else None,
                license_spdx=c["license_spdx"] if isinstance(c.get("license_spdx"), str) else None,
                created_at=c["created_at"] if isinstance(c.get("created_at"), str) else None,
                topics=_parse_topics(c.get("topics")),
                description_ru=c["description_ru"] if isinstance(c.get("description_ru"), str) else None,
            )
        )

    return DailyFeed(target_date=target_date, new_finds=new_finds, growing=growing)


def _published(conn: sqlite3.Connection, day: str, category: str | None = None) -> DailyFeed | None:
    rows = storage.fetch_edition(conn, day)
    if rows is None:
        return None
    statuses = security.assessments(conn, [(r["repo_id"], r["commit_sha"]) for r in rows])
    daily = DailyFeed(day, [], [])
    for row in rows:
        assessment = statuses[row["repo_id"]]
        if not assessment.excluded:
            data = dict(row)
            if category is not None and data.get("category") != category:
                continue
            data["topics"] = _parse_topics(data.get("topics"))
            item = FeedItem(**data, security_status=assessment.label, security_level=assessment.level)
            section = daily.new_finds if item.section == "new" else daily.growing
            section.append(item)
    return daily


def read_daily_feed(
    conn: sqlite3.Connection,
    target_date: str,
    cooldown_days: int = 7,
    category: str | None = None,
) -> DailyFeed:
    """Return the saved edition when available, otherwise preview the selection."""
    return _published(conn, target_date, category=category) or build_daily_feed(
        conn, target_date, cooldown_days=cooldown_days, category=category
    )


def publish_daily_feed(
    conn: sqlite3.Connection, target_date: str, cooldown_days: int = 7
) -> DailyFeed:
    """Atomically publish once per date. A repeated call reads the original edition."""
    if conn.in_transaction:
        raise ValueError("Publication requires a connection without a pending transaction")
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = _published(conn, target_date)
        if existing is not None:
            return existing
        daily = build_daily_feed(conn, target_date, cooldown_days=cooldown_days)
        items = daily.new_finds + daily.growing
        if not items:
            return daily
        conn.execute("INSERT INTO feed_editions (feed_date) VALUES (?)", (target_date,))
        conn.executemany(
            """
            INSERT INTO feed_items
                (feed_date, position, repo_id, run_id, section, stars_delta, selection_reason)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [(target_date, pos, i.repo_id, i.run_id, i.section, i.stars_delta, i.selection_reason)
             for pos, i in enumerate(items)],
        )
        return daily
