"""Pure validation functions for GitHub Search records according to contracts/README.md."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse


@dataclass(frozen=True)
class ValidatedRepository:
    """Normalized repository record that passed Compass contract checks."""

    repo_id: int
    full_name: str
    html_url: str
    description: str | None
    stars: int
    pushed_at: str | None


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


def _validate_github_url(value: Any) -> tuple[str | None, str | None]:
    if not isinstance(value, str) or not value.strip():
        return None, "must be a non-empty HTTPS URL"
    url = value.strip()
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return None, "scheme must be https"
    if parsed.netloc.lower() != "github.com":
        return None, "host must be github.com"
    path_parts = [part for part in parsed.path.split("/") if part]
    if len(path_parts) < 2:
        return None, "path must contain owner and repository"
    return url, None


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
    name_parts = [part for part in full_name.split("/") if part.strip()]
    if len(name_parts) != 2:
        return None, ("full_name", "must follow 'owner/repo' format")

    html_url, url_error = _validate_github_url(raw.get("html_url"))
    if url_error is not None or html_url is None:
        return None, ("html_url", url_error or "invalid URL")

    description = raw.get("description")
    if description is not None and not isinstance(description, str):
        return None, ("description", "must be a string or null")

    stars = raw.get("stargazers_count")
    if not _is_strict_int(stars) or stars < 0:
        return None, ("stargazers_count", "must be an integer >= 0")

    pushed_at, pushed_error = _normalize_utc_timestamp(raw.get("pushed_at"))
    if pushed_error is not None:
        return None, ("pushed_at", pushed_error)

    return (
        ValidatedRepository(
            repo_id=repo_id,
            full_name=full_name,
            html_url=html_url,
            description=description,
            stars=stars,
            pushed_at=pushed_at,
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
