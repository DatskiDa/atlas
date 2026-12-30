"""GitHub REST Search client for Voyager."""

from __future__ import annotations

import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Callable, Iterable

DEFAULT_QUERY = "topic:artificial-intelligence is:public archived:false fork:false"
GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"
GITHUB_REPO_BY_ID_URL = "https://api.github.com/repositories/{repo_id}"


class VoyagerError(Exception):
    """Raised when Voyager cannot fetch or parse data from an external source."""


class VoyagerHTTPError(VoyagerError):
    """An HTTP failure other than a rate limit."""

    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"GitHub API вернул HTTP {status}.")


class VoyagerTimeoutError(VoyagerError):
    """Raised when a request to an external source times out."""


class VoyagerRateLimitError(VoyagerError):
    """Raised when the external API rejects a request due to rate limiting."""

    def __init__(self, message: str, retry_after: float | None = None, status: int = 429) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.status = status


def _parse_retry_after(headers: Any) -> float | None:
    """Extract wait duration in seconds from Retry-After or X-RateLimit-Reset headers."""
    if headers is None:
        return None
    retry_after = headers.get("Retry-After")
    if retry_after is not None:
        try:
            return max(0.0, float(retry_after))
        except ValueError:
            pass
    reset_ts = headers.get("X-RateLimit-Reset")
    if reset_ts is not None:
        try:
            return max(0.0, float(reset_ts) - time.time())
        except ValueError:
            pass
    return None


def _is_rate_limit_403(exc: urllib.error.HTTPError) -> bool:
    headers = getattr(exc, "headers", None)
    if headers is not None:
        if headers.get("X-RateLimit-Remaining") == "0":
            return True
        if headers.get("Retry-After") is not None:
            return True
    if "rate limit" in str(exc.reason).lower():
        return True
    # A secondary limit can be reported in the JSON message alone.
    try:
        payload = json.loads(exc.read(8192))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and "rate limit" in str(payload.get("message", "")).lower()


def _build_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "atlas-voyager/0.1",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


# Only the scheduler subscribes. Never retain request headers or credentials.
quota_observer: ContextVar[Callable | None] = ContextVar("quota_observer", default=None)


def _observe_quota(headers):
    observer = quota_observer.get()
    if observer is None or headers is None:
        return
    resource = headers.get("X-RateLimit-Resource")
    if resource not in ("core", "search"):
        return
    try:
        values = {key: int(headers.get("X-RateLimit-" + key))
                  for key in ("Limit", "Remaining", "Reset")}
    except (TypeError, ValueError):
        return
    observer(resource, values)


def _get_json(
    url: str,
    timeout: float = 15.0,
    max_retries: int = 2,
    backoff_seconds: float = 1.0,
    sleeper: Callable[[float], None] = time.sleep,
) -> Any:
    """Perform a GET request to GitHub REST API with retries on transient failures."""
    request = urllib.request.Request(url, headers=_build_headers())
    attempts = max(1, max_retries + 1)

    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status = getattr(response, "status", 200)
                _observe_quota(getattr(response, "headers", None))
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            _observe_quota(exc.headers)
            if exc.code == 429 or (exc.code == 403 and _is_rate_limit_403(exc)):
                retry_after = _parse_retry_after(getattr(exc, "headers", None))
                wait_hint = f" Повторить через {int(retry_after)} с." if retry_after is not None else ""
                raise VoyagerRateLimitError(
                    f"GitHub API ограничил запросы (HTTP {exc.code}).{wait_hint}",
                    retry_after=retry_after,
                    status=exc.code,
                ) from exc
            if 500 <= exc.code < 600 and attempt < attempts - 1:
                sleeper(backoff_seconds * (2 ** attempt))
                continue
            raise VoyagerHTTPError(exc.code) from exc
        except (TimeoutError, socket.timeout) as exc:
            if attempt < attempts - 1:
                sleeper(backoff_seconds * (2 ** attempt))
                continue
            raise VoyagerTimeoutError("Превышено время ожидания ответа от GitHub API.") from exc
        except urllib.error.URLError as exc:
            is_timeout = isinstance(exc.reason, (TimeoutError, socket.timeout))
            if attempt < attempts - 1:
                sleeper(backoff_seconds * (2 ** attempt))
                continue
            if is_timeout:
                raise VoyagerTimeoutError("Превышено время ожидания ответа от GitHub API.") from exc
            raise VoyagerError(f"Не удалось подключиться к GitHub API: {exc.reason}") from exc
        except OSError as exc:
            if attempt < attempts - 1:
                sleeper(backoff_seconds * (2 ** attempt))
                continue
            raise VoyagerError(f"Сетевая ошибка при обращении к GitHub API: {exc}") from exc

        if status != 200:
            raise VoyagerError(f"GitHub API вернул неожиданный статус HTTP {status}.")

        try:
            return json.loads(body)
        except json.JSONDecodeError as exc:
            raise VoyagerError("GitHub API вернул некорректный JSON.") from exc

    raise VoyagerError("Не удалось получить ответ от GitHub API.")


def search_repositories(
    query: str = DEFAULT_QUERY,
    limit: int = 10,
    timeout: float = 15.0,
    sort: str | None = None,
    order: str = "desc",
    *, page: int = 1,
) -> list[dict[str, Any]]:
    """Fetch public repositories from GitHub REST Search API.

    Raises VoyagerError on network, timeout, HTTP, or JSON structure errors.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 100:
        raise ValueError("limit must be an integer between 1 and 100")
    if type(page) is not int or page < 1 or (page - 1) * limit >= 1000:
        raise ValueError("page outside GitHub search window")
    if sort is not None and sort not in {"stars", "forks", "help-wanted-issues", "updated"}:
        raise ValueError("sort must be one of: stars, forks, help-wanted-issues, updated")
    if order not in {"asc", "desc"}:
        raise ValueError("order must be 'asc' or 'desc'")

    query_params: dict[str, object] = {"q": query, "per_page": limit}
    if page > 1:
        query_params["page"] = page
    if sort is not None:
        query_params["sort"] = sort
        query_params["order"] = order
    params = urllib.parse.urlencode(query_params)
    url = f"{GITHUB_SEARCH_URL}?{params}"
    payload = _get_json(url, timeout=timeout)

    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise VoyagerError("Ответ GitHub API не содержит ожидаемый список 'items'.")

    return payload["items"][:limit]


def fetch_repository_by_id(repo_id: int, timeout: float = 15.0) -> dict[str, Any]:
    """Fetch a single public repository by its immutable numeric GitHub ID."""
    if not isinstance(repo_id, int) or isinstance(repo_id, bool) or repo_id <= 0:
        raise ValueError("repo_id must be a positive integer")

    url = GITHUB_REPO_BY_ID_URL.format(repo_id=repo_id)
    payload = _get_json(url, timeout=timeout)
    if not isinstance(payload, dict):
        raise VoyagerError("Ответ GitHub API по репозиторию не является JSON-объектом.")
    return payload


@dataclass(frozen=True)
class FetchFailure:
    repo_id: int
    reason: str
    status: int | None = None
    attempted: bool = True
    unavailable: bool = False


def fetch_repositories_by_ids(
    repo_ids: Iterable[int],
    timeout: float = 15.0,
    *,
    on_failure: Callable[[FetchFailure], None] | None = None,
) -> list[dict[str, Any]]:
    """Report unavailable repositories individually when a caller handles failures."""
    items = []
    remaining = iter(repo_ids)
    for repo_id in remaining:
        try:
            item = fetch_repository_by_id(repo_id, timeout=timeout)
            if item.get("id") != repo_id:
                raise VoyagerError("ID ответа не совпадает с запрошенным.")
            items.append(item)
        except VoyagerError as exc:
            if on_failure is None:
                raise
            status = exc.status if isinstance(exc, (VoyagerHTTPError, VoyagerRateLimitError)) else None
            unavailable = isinstance(exc, VoyagerHTTPError) and status in (403, 404, 410)
            on_failure(FetchFailure(repo_id, str(exc), status, unavailable=unavailable))
            if isinstance(exc, VoyagerRateLimitError) or status == 401:
                reason = "Ошибка авторизации" if status == 401 else "Лимит запросов"
                for skipped_id in remaining:
                    on_failure(FetchFailure(skipped_id, reason, attempted=False))
                break
    return items
