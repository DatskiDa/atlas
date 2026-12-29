"""Opt-in checks of direct, explicitly pinned public dependencies."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path
import urllib.request
from http.client import HTTPException
from urllib.error import HTTPError

from atlas.check_worker import MAX_ASSET_BYTES, MAX_MANIFEST_BYTES, CheckError

OSV_URL = "https://api.osv.dev/v1/querybatch"
GITHUB = "https://api.github.com"
MANIFESTS = ("requirements.txt", "package.json", "package-lock.json", "pylock.toml")
MAX_PACKAGES = 100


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


def public_repo(repo_id: int, expected_name: str) -> dict:
    repo = _request(f"{GITHUB}/repositories/{repo_id}")
    if (repo.get("id") != repo_id or repo.get("private") is not False
            or repo.get("visibility") != "public" or repo.get("full_name") != expected_name
            or not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+", expected_name)):
        raise CheckError("Сначала обновите сведения о публичном проекте.")
    return repo


def public_head(repo_id: int, expected_name: str) -> dict:
    repo = public_repo(repo_id, expected_name)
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


def run_worker(task: str, data: bytes) -> list:
    limit = MAX_ASSET_BYTES if task == "asset" else MAX_MANIFEST_BYTES
    if len(data) > limit:
        raise CheckError("Файл превышает лимит.")
    # No project search path, user site packages, credentials or inherited stdin.
    env = {k: os.environ[k] for k in ("SystemRoot", "WINDIR", "SystemDrive") if k in os.environ}
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", str(Path(__file__).with_name("check_worker.py")), task],
            input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=15, env=env, check=True,
        )
        result = json.loads(proc.stdout)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise CheckError("Проверка прервана или исчерпан лимит ресурсов.") from exc
    if not isinstance(result, list) or len(result) != 2:
        raise CheckError(result.get("error", "Ошибка проверки.") if isinstance(result, dict)
                         else "Некорректный ответ процесса.")
    return result


def pinned_packages(filename: str, content: str) -> tuple[list[tuple[str, str]], int]:
    if filename not in MANIFESTS:
        raise CheckError("Формат не поддерживается.")
    pairs, skipped = run_worker(filename, content.encode("utf-8"))
    return [(name, version) for name, version in pairs], skipped


def check_osv(filename: str, content: str) -> tuple[str, str]:
    pairs, skipped = pinned_packages(filename, content)
    if not pairs:
        raise CheckError("Нет зависимостей с точными версиями.")
    ecosystem = "PyPI" if filename in ("requirements.txt", "pylock.toml") else "npm"
    findings = []
    for start in range(0, len(pairs), MAX_PACKAGES):
        findings.extend(_check_batch(ecosystem, pairs[start:start + MAX_PACKAGES]))
    scope = f"OSV · пар пакет/версия проверено {len(pairs)}, пропущено {skipped}."
    if findings:
        return "warning", f"{scope} Совпадений {len(findings)}. " + ", ".join(findings[:5])
    if skipped:
        return "warning", scope + " Проверка неполная."
    return "no_findings", scope + " Совпадений нет. Безопасность не гарантируется."


def _check_batch(ecosystem: str, pairs: list[tuple[str, str]]) -> list[str]:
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
    return findings
