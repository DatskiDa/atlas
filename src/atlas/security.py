"""Isolated, static security report storage and manifest checks for Atlas Stage 5.

Never executes external code or installers. Reports are strictly bound to
(repo_id, version_ref) so a new unverified version never inherits an old report.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass

MAX_MANIFEST_BYTES = 512 * 1024
VALID_CHECK_KINDS = {"dependencies", "source", "release_file"}
VALID_STATUSES = {"no_findings", "warning", "critical", "error"}
UNVERIFIED_LABEL = "Не проверено"


@dataclass(frozen=True)
class SecurityReport:
    """Version-bound security check report."""

    report_id: str
    repo_id: int
    version_ref: str
    check_kind: str
    checked_at: str
    scope: str
    status: str
    summary: str


def inspect_dependency_manifest(
    filename: str,
    content: str,
    known_advisories: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Statically inspect a requirements.txt or package.json manifest without executing code.

    Returns (status, summary).
    """
    if len(content.encode("utf-8")) > MAX_MANIFEST_BYTES:
        return "error", f"Файл {filename} превышает лимит размера ({MAX_MANIFEST_BYTES} байт)."

    if not known_advisories:
        return "error", "База предупреждений недоступна или пуста."
    advisories = {k.lower(): v for k, v in known_advisories.items()}
    findings: list[str] = []
    warnings: list[str] = []

    lower_name = filename.lower()
    if lower_name.endswith("requirements.txt"):
        for raw_line in content.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue
            lower_line = line.lower()
            if lower_line.startswith("http://"):
                warnings.append(f"небезопасная HTTP-ссылка: {line}")
            if lower_line in advisories:
                findings.append(f"{line}: {advisories[lower_line]}")
            else:
                pkg_name = lower_line.split("==")[0].split(">=")[0].split("<=")[0].strip()
                if pkg_name in advisories:
                    findings.append(f"{pkg_name}: {advisories[pkg_name]}")
    elif lower_name.endswith("package.json"):
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            return "error", f"Некорректный JSON в {filename}."
        if not isinstance(data, dict):
            return "error", f"Ожидался JSON-объект в {filename}."
        for section in ("dependencies", "devDependencies"):
            deps = data.get(section)
            if not isinstance(deps, dict):
                continue
            for pkg, ver in deps.items():
                spec = f"{pkg}=={ver}".lower()
                pkg_lower = str(pkg).lower()
                if isinstance(ver, str) and ver.lower().startswith("http://"):
                    warnings.append(f"небезопасная HTTP-ссылка: {pkg} ({ver})")
                if spec in advisories:
                    findings.append(f"{pkg}@{ver}: {advisories[spec]}")
                elif pkg_lower in advisories:
                    findings.append(f"{pkg}: {advisories[pkg_lower]}")
    else:
        return "error", f"Неподдерживаемый формат файла для проверки зависимостей: {filename}."

    if findings:
        return "critical", "Критические уязвимости: " + "; ".join(findings)
    if warnings:
        return "warning", "Предупреждения: " + "; ".join(warnings)
    return "no_findings", f"Проверен {filename}: обнаружений нет (не гарантирует безопасность)."


def save_security_report(conn: sqlite3.Connection, report: SecurityReport) -> None:
    """Persist a version-bound security report."""
    if not re.fullmatch(r"[0-9a-f]{40}", report.version_ref):
        raise ValueError("A full Git commit SHA is required")
    if report.check_kind not in VALID_CHECK_KINDS:
        raise ValueError(f"Unsupported check_kind: {report.check_kind}")
    if report.status not in VALID_STATUSES:
        raise ValueError(f"Unsupported status: {report.status}")

    with conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO security_reports (
                report_id, repo_id, version_ref, check_kind, checked_at, scope, status, summary
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report.report_id,
                report.repo_id,
                report.version_ref,
                report.check_kind,
                report.checked_at,
                report.scope,
                report.status,
                report.summary,
            ),
        )


def get_version_security_status(
    conn: sqlite3.Connection,
    repo_id: int,
    version_ref: str | None,
) -> tuple[str, bool]:
    """Return (display_label, exclude_from_feed) strictly for (repo_id, version_ref).

    A new unverified version_ref never inherits reports from earlier versions.
    """
    return version_statuses(conn, [(repo_id, version_ref)])[repo_id]


def version_statuses(
    conn: sqlite3.Connection, versions: list[tuple[int, str | None]]
) -> dict[int, tuple[str, bool]]:
    """Fetch one selected version per repository in batches of up to 800 parameters."""
    reports: dict[int, list[sqlite3.Row]] = {key: [] for key, _ in versions}
    pairs = [(key, ref) for key, ref in versions if ref and re.fullmatch(r"[0-9a-f]{40}", ref)]
    for start in range(0, len(pairs), 400):
        batch = pairs[start:start + 400]
        placeholders = ", ".join(["(?, ?)"] * len(batch))
        rows = conn.execute(
            f"""
            WITH wanted(repo_id, version_ref) AS (VALUES {placeholders})
            SELECT r.repo_id, r.check_kind, r.status, r.summary, r.checked_at, r.scope
            FROM wanted JOIN security_reports AS r USING (repo_id, version_ref)
            ORDER BY r.checked_at DESC, r.rowid DESC
            """,
            [value for pair in batch for value in pair],
        )
        for row in rows:
            reports[row["repo_id"]].append(row)
    return {key: _summarize(rows) for key, rows in reports.items()}


def _summarize(rows: list[sqlite3.Row]) -> tuple[str, bool]:
    if not rows:
        return UNVERIFIED_LABEL, False

    latest = {}
    completed = {}
    for row in rows:
        key = (row["check_kind"], row["scope"])
        latest.setdefault(key, row)
        if row["status"] != "error":
            completed.setdefault(key, row)

    # An interrupted recheck cannot clear a previous critical finding.
    for row in completed.values():
        if row["status"] == "critical":
            return f"Исключён ({row['scope']}, {row['checked_at']}): {row['summary']}", True

    labels = {"error": "Ошибка проверки", "warning": "Предупреждение",
              "no_findings": "Проверено"}
    parts = [
        f"{labels[row['status']]} ({row['scope']}, {row['checked_at']}): {row['summary']}"
        for row in latest.values()
    ]
    return " | ".join(parts), False
