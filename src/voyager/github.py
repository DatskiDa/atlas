"""GitHub REST Search client for Voyager."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_QUERY = "topic:artificial-intelligence archived:false fork:false"
GITHUB_SEARCH_URL = "https://api.github.com/search/repositories"


class VoyagerError(Exception):
    """Raised when Voyager cannot fetch or parse data from an external source."""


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
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise VoyagerError("GitHub API вернул некорректный JSON.") from exc

    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise VoyagerError("Ответ GitHub API не содержит ожидаемый список 'items'.")

    return payload["items"][:limit]
