"""Opt-in checks of direct, explicitly pinned public dependencies."""

from __future__ import annotations

import base64
import json
import re
import urllib.request
from http.client import HTTPException
from urllib.error import HTTPError

MAX_MANIFEST_BYTES = 512 * 1024

OSV_URL = "https://api.osv.dev/v1/querybatch"
GITHUB = "https://api.github.com"
MANIFESTS = ("requirements.txt", "package.json")
MAX_PACKAGES = 100


class CheckError(Exception):
    """The requested coverage could not be established."""


def _request(url: str, payload: dict | None = None) -> dict:
    # No GitHub credentials. The check is limited to public content.
    body = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=body, headers={
        "User-Agent": "atlas-dependencies", "Content-Type": "application/json",
    })
    limit = 2 * 1024 * 1024
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            raw = response.read(limit + 1)
        if len(raw) > limit:
            raise CheckError("Слишком большой ответ сервиса.")
        result = json.loads(raw)
    except HTTPError as exc:
        raise CheckError(f"HTTP {exc.code}") from exc
    except (OSError, HTTPException, ValueError, RecursionError) as exc:
        raise CheckError("Сервис недоступен или вернул некорректный ответ.") from exc
    if not isinstance(result, dict):
        raise CheckError("Ожидался JSON-объект.")
    return result


def public_head(repo_id: int, expected_name: str) -> dict:
    repo = _request(f"{GITHUB}/repositories/{repo_id}")
    if (repo.get("id") != repo_id or repo.get("private") is not False
            or repo.get("visibility") != "public" or repo.get("full_name") != expected_name
            or not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", expected_name)):
        raise CheckError("Сначала обновите сведения о публичном проекте.")
    head = _request(f"{GITHUB}/repos/{expected_name}/commits/HEAD")
    sha = head.get("sha")
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
        raise CheckError("Не удалось подтвердить SHA.")
    return dict(repo, commit_sha=sha)


def read_manifest(repo: dict, filename: str) -> str:
    if filename not in MANIFESTS:
        raise CheckError("Формат не поддерживается.")
    url = f"{GITHUB}/repos/{repo['full_name']}/contents/{filename}?ref={repo['commit_sha']}"
    data = _request(url)
    if (data.get("type") != "file" or data.get("encoding") != "base64"
            or data.get("path") != filename or not isinstance(data.get("content"), str)):
        raise CheckError("Манифест недоступен.")
    try:
        raw = base64.b64decode("".join(data["content"].split()), validate=True)
        if len(raw) > MAX_MANIFEST_BYTES or len(raw) != data.get("size"):
            raise CheckError("Превышен лимит размера или получен неполный файл.")
        return raw.decode("utf-8-sig")
    except ValueError as exc:
        raise CheckError("Ошибка декодирования манифеста.") from exc


def pinned_packages(filename: str, content: str) -> tuple[list[tuple[str, str]], int]:
    """Return supported name/version pairs and the number of skipped declarations."""
    if len(content.encode("utf-8")) > MAX_MANIFEST_BYTES:
        raise CheckError("Превышен лимит размера манифеста.")
    pairs = []
    skipped = 0
    if filename == "requirements.txt":
        for line in content.splitlines():
            line = line.partition("#")[0].strip()
            if not line:
                continue
            match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*(\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?)", line)
            if match:
                pairs.append(match.groups())
            else:
                skipped += 1
    elif filename == "package.json":
        try:
            data = json.loads(content)
        except (ValueError, RecursionError) as exc:
            raise CheckError("Некорректный package.json.") from exc
        if not isinstance(data, dict):
            raise CheckError("Некорректный package.json.")
        for key in ("dependencies", "devDependencies"):
            deps = data.get(key, {})
            if not isinstance(deps, dict):
                raise CheckError(f"Некорректная секция {key}.")
            for name, version in deps.items():
                if (re.fullmatch(r"(@[\w.-]+/)?[\w.-]+", name, re.ASCII)
                        and isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version)):
                    pairs.append((name, version))
                else:
                    skipped += 1
    else:
        raise CheckError("Формат не поддерживается.")
    return list(dict.fromkeys(pairs)), skipped


def check_osv(filename: str, content: str) -> tuple[str, str]:
    pairs, skipped = pinned_packages(filename, content)
    if not 1 <= len(pairs) <= MAX_PACKAGES:
        raise CheckError("Для проверки требуется от 1 до 100 точных версий.")
    ecosystem = "PyPI" if filename == "requirements.txt" else "npm"
    queries = [{"package": {"ecosystem": ecosystem, "name": name}, "version": version}
               for name, version in pairs]
    results = _request(OSV_URL, {"queries": queries}).get("results")
    if not isinstance(results, list) or len(results) != len(pairs):
        raise CheckError("Неполный ответ OSV.")
    findings = []
    for (name, version), result in zip(pairs, results):
        if not isinstance(result, dict) or set(result) - {"vulns"}:
            raise CheckError("Неполный или неожиданный ответ OSV.")
        vulns = result.get("vulns", [])
        if not isinstance(vulns, list):
            raise CheckError("Некорректный ответ OSV.")
        for entry in vulns:
            if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not entry["id"]:
                raise CheckError("Предупреждение OSV без идентификатора.")
            findings.append(f"{name} {version}: {entry['id']}")
    scope = f"OSV · прямых зависимостей проверено {len(pairs)}, пропущено {skipped}."
    if findings:
        return "warning", f"{scope} Совпадений {len(findings)}. " + ", ".join(findings[:5])
    if skipped:
        return "warning", scope + " Проверка неполная."
    return "no_findings", scope + " Совпадений нет. Безопасность не гарантируется."
