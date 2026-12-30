"""Discovery Engine for Atlas: profile-based discovery of fresh and rising GitHub tools."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from atlas import storage
from compass.validation import RejectedRecord, ValidatedRepository, validate_batch
from voyager.github import (
    VoyagerError,
    VoyagerHTTPError,
    VoyagerRateLimitError,
    search_repositories,
)


@dataclass(frozen=True)
class FilteredRecord:
    """Explanation for a valid repository filtered out as discovery noise."""

    repo_id: int
    full_name: str
    reason: str


@dataclass(frozen=True)
class DiscoveryProfile:
    """Declarative search profile for discovering public GitHub repositories."""

    name: str
    category: str
    title: str
    base_terms: tuple[str, ...]
    min_stars: int = 10
    max_stars: int | None = 2000
    created_within_days: int | None = None
    pushed_within_days: int | None = None
    sort: str = "stars"
    limit: int = 10


@dataclass(frozen=True)
class ProfileFailure:
    """Failure details when a discovery profile could not be fetched."""

    profile: str
    reason: str
    attempted: bool = True


@dataclass(frozen=True)
class DiscoveryResult:
    """Summary of one multi-profile discovery run."""

    run_id: str
    observed_at: str
    completed_profiles: tuple[str, ...]
    failed_profiles: tuple[ProfileFailure, ...]
    accepted: int
    newly_discovered: int
    updated_existing: int
    rejections: tuple[RejectedRecord, ...]
    filtered_noise: tuple[FilteredRecord, ...] = ()


DEFAULT_PROFILES: tuple[DiscoveryProfile, ...] = (
    DiscoveryProfile(
        name="ai-fresh",
        category="ai",
        title="Свежие ИИ-инструменты",
        base_terms=("topic:artificial-intelligence",),
        min_stars=10,
        max_stars=2000,
        created_within_days=45,
        sort="stars",
        limit=10,
    ),
    DiscoveryProfile(
        name="ai-rising",
        category="ai",
        title="Активные ИИ-проекты",
        base_terms=("topic:artificial-intelligence",),
        min_stars=50,
        max_stars=5000,
        pushed_within_days=14,
        sort="updated",
        limit=10,
    ),
    DiscoveryProfile(
        name="python-tools",
        category="python",
        title="Свежие Python-утилиты",
        base_terms=("language:python", "topic:cli"),
        min_stars=10,
        max_stars=2000,
        created_within_days=60,
        sort="stars",
        limit=10,
    ),
    DiscoveryProfile(
        name="automation",
        category="automation",
        title="Инструменты автоматизации",
        base_terms=("topic:automation",),
        min_stars=10,
        max_stars=2000,
        created_within_days=60,
        sort="stars",
        limit=10,
    ),
    DiscoveryProfile(
        name="open-alternatives",
        category="alternatives",
        title="Открытые self-hosted альтернативы",
        base_terms=("topic:self-hosted",),
        min_stars=20,
        max_stars=3000,
        created_within_days=90,
        sort="stars",
        limit=10,
    ),
)

PROFILE_MAP: dict[str, DiscoveryProfile] = {p.name: p for p in DEFAULT_PROFILES}
PROFILE_NAMES: tuple[str, ...] = tuple(p.name for p in DEFAULT_PROFILES)
CATEGORY_NAMES: tuple[str, ...] = tuple(dict.fromkeys(p.category for p in DEFAULT_PROFILES)) + (
    "data", "devtools", "security", "databases",
)

_SPAM_DESCRIPTION_PHRASES: tuple[str, ...] = (
    "adapted from a trending project",
    "cloned from a trending",
    "mirror of ",
)
_LIST_DESCRIPTION_PHRASES: tuple[str, ...] = (
    "curated list",
    "awesome list",
    "collection of papers",
    "papers.",
)


def classify_noise(record: ValidatedRepository) -> str | None:
    """Return a human-readable noise reason if the repository looks like non-tool noise."""
    repo_name = record.full_name.split("/", 1)[1].lower()
    desc = (record.description or "").strip().lower()

    for phrase in _SPAM_DESCRIPTION_PHRASES:
        if phrase in desc:
            return "шаблонное/клонированное описание"

    if repo_name.startswith(("awesome-", "awesome_")):
        return "список ссылок (awesome-репозиторий)"

    if record.language is None and any(phrase in desc for phrase in _LIST_DESCRIPTION_PHRASES):
        return "подборка материалов без кода"

    return None


def filter_noise(
    records: Sequence[ValidatedRepository],
) -> tuple[list[ValidatedRepository], list[FilteredRecord]]:
    """Split validated repositories into kept tools and filtered noise records."""
    kept: list[ValidatedRepository] = []
    filtered: list[FilteredRecord] = []
    for record in records:
        reason = classify_noise(record)
        if reason is not None:
            filtered.append(FilteredRecord(record.repo_id, record.full_name, reason))
        else:
            kept.append(record)
    return kept, filtered


def build_query(profile: DiscoveryProfile, as_of: date) -> str:
    """Build a deterministic GitHub Search query for a discovery profile."""
    parts = list(profile.base_terms)
    parts.extend(("is:public", "archived:false", "fork:false"))

    if profile.max_stars is not None:
        parts.append(f"stars:{profile.min_stars}..{profile.max_stars}")
    else:
        parts.append(f"stars:>={profile.min_stars}")

    if profile.created_within_days is not None:
        since_created = (as_of - timedelta(days=profile.created_within_days)).isoformat()
        parts.append(f"created:>={since_created}")

    if profile.pushed_within_days is not None:
        since_pushed = (as_of - timedelta(days=profile.pushed_within_days)).isoformat()
        parts.append(f"pushed:>={since_pushed}")

    return " ".join(parts)


def resolve_profiles(
    names: Sequence[str] | None = None,
    per_profile: int | None = None,
) -> list[DiscoveryProfile]:
    """Select profiles by name and optionally override per-profile result limit."""
    if per_profile is not None and (
        not isinstance(per_profile, int) or isinstance(per_profile, bool) or per_profile < 1 or per_profile > 10
    ):
        raise ValueError("per_profile must be an integer between 1 and 10")

    selected = list(DEFAULT_PROFILES) if not names else []
    if names:
        seen: set[str] = set()
        for name in names:
            if name not in PROFILE_MAP:
                raise ValueError(f"Unknown discovery profile: {name}")
            if name not in seen:
                seen.add(name)
                selected.append(PROFILE_MAP[name])

    if per_profile is None:
        return selected

    return [
        DiscoveryProfile(
            name=p.name,
            category=p.category,
            title=p.title,
            base_terms=p.base_terms,
            min_stars=p.min_stars,
            max_stars=p.max_stars,
            created_within_days=p.created_within_days,
            pushed_within_days=p.pushed_within_days,
            sort=p.sort,
            limit=per_profile,
        )
        for p in selected
    ]


def _default_fetcher(query: str, limit: int, sort: str | None) -> list[dict[str, Any]]:
    return search_repositories(query=query, limit=limit, sort=sort)


def discover_repositories(
    db_path: Path | str,
    profiles: Sequence[DiscoveryProfile] | None = None,
    as_of: date | None = None,
    run_id: str | None = None,
    observed_at: str | None = None,
    fetcher: Callable[[str, int, str | None], list[dict[str, Any]]] | None = None,
    apply_noise_filter: bool = True,
    *, new_limit: int | None = None,
) -> DiscoveryResult:
    """Run discovery across profiles, deduplicate across profiles, validate, and persist."""
    actual_profiles = list(profiles) if profiles is not None else list(DEFAULT_PROFILES)
    if not actual_profiles:
        raise ValueError("At least one discovery profile is required")

    now_utc = datetime.now(timezone.utc)
    actual_observed_at = observed_at or now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    actual_as_of = as_of or datetime.fromisoformat(actual_observed_at.replace("Z", "+00:00")).date()
    actual_run_id = run_id or uuid.uuid4().hex
    actual_fetcher = fetcher or _default_fetcher

    raw_items: list[dict[str, Any]] = []
    seen_raw_ids: set[int] = set()
    discovery_meta: dict[int, tuple[str, str]] = {}
    completed: list[str] = []
    failed: list[ProfileFailure] = []

    profile_iter = iter(actual_profiles)
    for profile in profile_iter:
        query = build_query(profile, actual_as_of)
        try:
            items = actual_fetcher(query, profile.limit, profile.sort)
        except VoyagerError as exc:
            failed.append(ProfileFailure(profile=profile.name, reason=str(exc), attempted=True))
            status = exc.status if isinstance(exc, (VoyagerHTTPError, VoyagerRateLimitError)) else None
            if isinstance(exc, VoyagerRateLimitError) or status == 401:
                stop_reason = "Ошибка авторизации" if status == 401 else "Лимит запросов"
                for remaining in profile_iter:
                    failed.append(
                        ProfileFailure(profile=remaining.name, reason=stop_reason, attempted=False)
                    )
                break
            continue

        completed.append(profile.name)
        for item in items:
            item_id = item.get("id") if isinstance(item, dict) else None
            if isinstance(item_id, int) and not isinstance(item_id, bool):
                if item_id in seen_raw_ids:
                    continue
                seen_raw_ids.add(item_id)
                discovery_meta[item_id] = (profile.category, profile.name)
            raw_items.append(item)

    if not completed:
        return DiscoveryResult(
            run_id=actual_run_id,
            observed_at=actual_observed_at,
            completed_profiles=(),
            failed_profiles=tuple(failed),
            accepted=0,
            newly_discovered=0,
            updated_existing=0,
            rejections=(),
        )

    batch = validate_batch(raw_items)
    if apply_noise_filter:
        kept_records, filtered_noise = filter_noise(batch.accepted)
    else:
        kept_records, filtered_noise = list(batch.accepted), []

    query_label = "discover:" + ",".join(completed)

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        known_before = set(storage.list_known_repo_ids(conn))
        if new_limit is not None:
            if new_limit < 1:
                raise ValueError("new_limit must be positive")
            kept_records = [r for r in kept_records if r.repo_id not in known_before][:new_limit]
        storage.save_run(
            conn=conn,
            run_id=actual_run_id,
            observed_at=actual_observed_at,
            query=query_label,
            records=kept_records,
            rejections=batch.rejected,
            hidden_ids=batch.hidden_ids,
            discovery_meta=discovery_meta,
        )
    finally:
        conn.close()

    newly_discovered = sum(1 for r in kept_records if r.repo_id not in known_before)
    updated_existing = len(kept_records) - newly_discovered

    return DiscoveryResult(
        run_id=actual_run_id,
        observed_at=actual_observed_at,
        completed_profiles=tuple(completed),
        failed_profiles=tuple(failed),
        accepted=len(kept_records),
        newly_discovered=newly_discovered,
        updated_existing=updated_existing,
        rejections=tuple(batch.rejected),
        filtered_noise=tuple(filtered_noise),
    )
