"""Pure validation functions for GitHub Search records according to contracts/README.md."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
import re


@dataclass(frozen=True)
class ValidatedRepository:
    """Normalized repository record that passed Compass contract checks."""

    repo_id: int
    full_name: str
    html_url: str
    description: str | None
    stars: int
    pushed_at: str | None
    commit_sha: str | None = None
    language: str | None = None
    topics: tuple[str, ...] = ()
    created_at: str | None = None
    license_spdx: str | None = None


@dataclass(frozen=True)
class RejectedRecord:
    """Explanation for a record rejected by Compass."""

    index: int
    field: str
    reason: str


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating a batch of raw records."""

    accepted: list[ValidatedRepository]
    rejected: list[RejectedRecord]
    hidden_ids: set[int]


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _normalize_utc_timestamp(value: Any) -> tuple[str | None, str | None]:
    if value is None:
        return None, None
    if not isinstance(value, str) or not value.strip():
        return None, "must be a UTC ISO-8601 string or null"

    raw = value.strip()
    iso_candidate = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError:
        return None, "invalid ISO-8601 timestamp"

    if parsed.tzinfo is None:
        return None, "timestamp must include timezone (UTC)"

    utc_dt = parsed.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ"), None


def validate_record(raw: Any) -> tuple[ValidatedRepository | None, tuple[str, str] | None]:
    """Validate a single raw GitHub Search item.

    Returns (ValidatedRepository, None) on success or (None, (field, reason)) on failure.
    """
    if not isinstance(raw, dict):
        return None, ("record", "must be a JSON object")

    repo_id = raw.get("id")
    if not _is_strict_int(repo_id) or repo_id <= 0:
        return None, ("id", "must be a positive integer")

    if raw.get("private") is not False or raw.get("visibility", "public") != "public":
        return None, ("private", "repository must be public")

    full_name = raw.get("full_name")
    if not isinstance(full_name, str) or not full_name.strip():
        return None, ("full_name", "must be a non-empty string")
    full_name = full_name.strip()
    if not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9._-]+", full_name) or full_name.split("/")[1] in {".", ".."}:
        return None, ("full_name", "must follow 'owner/repo' format")

    html_url = raw.get("html_url")
    expected = f"https://github.com/{full_name}"
    if not isinstance(html_url, str) or html_url.removesuffix("/").lower() != expected.lower():
        return None, ("html_url", "expected the GitHub repository URL matching full_name")

    description = raw.get("description")
    if description is not None and not isinstance(description, str):
        return None, ("description", "must be a string or null")

    stars = raw.get("stargazers_count")
    if not _is_strict_int(stars) or stars < 0:
        return None, ("stargazers_count", "must be an integer >= 0")

    sha = raw.get("commit_sha")
    if sha is not None and (not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha)):
        return None, ("commit_sha", "expected a full lowercase Git commit SHA")

    pushed_at, pushed_error = _normalize_utc_timestamp(raw.get("pushed_at"))
    if pushed_error is not None:
        return None, ("pushed_at", pushed_error)

    created_at, created_error = _normalize_utc_timestamp(raw.get("created_at"))
    if created_error is not None:
        return None, ("created_at", created_error)

    raw_language = raw.get("language")
    if raw_language is not None and not isinstance(raw_language, str):
        return None, ("language", "must be a string or null")
    language = raw_language.strip() if isinstance(raw_language, str) and raw_language.strip() else None

    raw_topics = raw.get("topics")
    topics: list[str] = []
    if raw_topics is not None:
        if not isinstance(raw_topics, list) or not all(isinstance(t, str) for t in raw_topics):
            return None, ("topics", "must be a list of strings or null")
        seen_topics: set[str] = set()
        for topic in raw_topics:
            normalized = topic.strip().lower()
            if normalized and normalized not in seen_topics:
                seen_topics.add(normalized)
                topics.append(normalized)
            if len(topics) >= 20:
                break

    raw_license = raw.get("license")
    license_spdx: str | None = None
    if raw_license is not None:
        if not isinstance(raw_license, dict):
            return None, ("license", "must be a JSON object or null")
        spdx = raw_license.get("spdx_id")
        if spdx is not None and not isinstance(spdx, str):
            return None, ("license", "spdx_id must be a string or null")
        if isinstance(spdx, str) and spdx.strip() and spdx.strip().upper() != "NOASSERTION":
            license_spdx = spdx.strip()

    return (
        ValidatedRepository(
            repo_id=repo_id,
            full_name=full_name,
            html_url=html_url,
            description=description,
            stars=stars,
            pushed_at=pushed_at,
            commit_sha=sha,
            language=language,
            topics=tuple(topics),
            created_at=created_at,
            license_spdx=license_spdx,
        ),
        None,
    )


def validate_batch(items: list[Any]) -> ValidationResult:
    """Validate a list of raw items and deduplicate by repo_id within the batch."""
    accepted: list[ValidatedRepository] = []
    rejected: list[RejectedRecord] = []
    seen_ids: set[int] = set()
    hidden_ids: set[int] = set()

    for idx, item in enumerate(items):
        record, error = validate_record(item)
        if error is not None or record is None:
            field, reason = error if error is not None else ("record", "unknown error")
            if field == "private":
                hidden_ids.add(item["id"])
            rejected.append(RejectedRecord(index=idx, field=field, reason=reason))
            continue

        if record.repo_id in seen_ids:
            rejected.append(
                RejectedRecord(
                    index=idx,
                    field="id",
                    reason=f"duplicate repo_id {record.repo_id} in batch",
                )
            )
            continue

        seen_ids.add(record.repo_id)
        accepted.append(record)

    return ValidationResult(accepted=accepted, rejected=rejected, hidden_ids=hidden_ids)
