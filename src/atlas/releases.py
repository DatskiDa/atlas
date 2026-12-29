"""Verify a selected local release asset against GitHub without executing it."""

from __future__ import annotations

import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from atlas import dependencies as dep


@dataclass(frozen=True)
class Asset:
    commit: str
    tag: str
    filename: str
    size: int
    digest: str

    @property
    def scope(self) -> str:
        return f"{self.tag} / {self.filename} / sha256:{self.digest}"


def latest_asset(repo_id: int, name: str, filename: str) -> Asset:
    dep.public_repo(repo_id, name)
    base = f"{dep.GITHUB}/repos/{name}"
    release = dep._request(f"{base}/releases/latest")
    tag, assets = release.get("tag_name"), release.get("assets")
    if not isinstance(tag, str) or not tag or not isinstance(assets, list):
        raise dep.CheckError("Неполные сведения о релизе.")
    matches = [a for a in assets if isinstance(a, dict) and a.get("name") == filename]
    if len(matches) != 1 or matches[0].get("state") != "uploaded":
        raise dep.CheckError("Файл не найден в последнем опубликованном релизе.")
    digest, size = matches[0].get("digest"), matches[0].get("size")
    if not isinstance(digest, str) or not re.fullmatch("sha256:[a-f0-9]{64}", digest):
        raise dep.CheckError("GitHub не предоставил SHA-256 файла.")
    if type(size) is not int or not 0 < size <= dep.MAX_ASSET_BYTES:
        raise dep.CheckError("Поддерживаются непустые файлы до 16 МиБ.")
    ref = quote("refs/tags/" + tag, safe="")
    sha = dep._request(f"{base}/commits/{ref}").get("sha")
    if not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{40}", sha):
        raise dep.CheckError("Не удалось определить коммит тега релиза.")
    return Asset(sha, tag, filename, size, digest[7:])


def scan_asset(asset: Asset, path: Path) -> tuple[str, str]:
    if sys.platform != "win32":
        raise dep.CheckError("Для проверки файла необходим Windows AMSI.")
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size != asset.size:
            raise dep.CheckError("Ожидался обычный файл с размером из релиза.")
        with path.open("rb") as stream:
            data = stream.read(dep.MAX_ASSET_BYTES + 1)
    except OSError as exc:
        raise dep.CheckError("Не удалось прочитать локальный файл.") from exc
    if len(data) != asset.size or hashlib.sha256(data).hexdigest() != asset.digest:
        raise dep.CheckError("SHA-256 не совпал с GitHub. Не запускайте этот файл.")
    try:
        status, summary = dep.run_worker("asset", data)
    except dep.CheckError as exc:
        return "error", str(exc)
    if status not in {"no_findings", "warning", "critical"} or not isinstance(summary, str):
        return "error", "Некорректный ответ антивируса."
    return status, summary
