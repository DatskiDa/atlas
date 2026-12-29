"""GitHub REST Search client for Voyager."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterable

DEFAULT_QUERY = "topic:artificial-intelligence archived:false fork:false"
GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"
GITHUB_REPO_BY_ID_URL = "https://api.github.com/repositories/{repo_id}"


class VoyagerError(Exception):
    """Raised when Voyager cannot fetch or parse data from an external source."""


def _get_json(url: str, timeout: float = 15.0) -> Any:
    """Perform a GET request to GitHub REST API and return parsed JSON."""
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "atlas-voyager/0.1",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            raise VoyagerError(
                "GitHub API вернул 403 (возможно, превышен лимит запросов без токена)."
            ) from exc
        raise VoyagerError(f"GitHub API вернул HTTP {exc.code}: {exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise VoyagerError(f"Не удалось подключиться к GitHub API: {exc.reason}") from exc
    except TimeoutError as exc:
        raise VoyagerError("Превышено время ожидания ответа от GitHub API.") from exc
    except OSError as exc:
        raise VoyagerError(f"Сетевая ошибка при обращении к GitHub API: {exc}") from exc

    if status != 200:
        raise VoyagerError(f"GitHub API вернул неожиданный статус HTTP {status}.")

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise VoyagerError("GitHub API вернул некорректный JSON.") from exc


def search_repositories(
    query: str = DEFAULT_QUERY,
    limit: int = 10,
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """Fetch public repositories from GitHub REST Search API.

    Raises VoyagerError on network, timeout, HTTP, or JSON structure errors.
    """
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1 or limit > 10:
        raise ValueError("limit must be an integer between 1 and 10")

    params = urllib.parse.urlencode({"q": query, "per_page": limit})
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


def fetch_repositories_by_ids(
    repo_ids: Iterable[int],
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    """Fetch fresh metadata for a sequence of known repository IDs."""
    return [fetch_repository_by_id(repo_id, timeout=timeout) for repo_id in repo_ids]
