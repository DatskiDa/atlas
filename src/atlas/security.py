"""Static security report storage and manifest checks for Atlas Stage 5.

Never executes external code or installers. Reports are strictly bound to
(repo_id, version_ref) so a new unverified version never inherits an old report.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from atlas.dependencies import CheckError, pinned_packages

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
    """Offline checks against an explicitly supplied list of critical advisories."""
    if not known_advisories:
        return "error", "База предупреждений недоступна или пуста."
    try:
        pairs, skipped = pinned_packages(filename, content)
    except CheckError as exc:
        return "error", str(exc)
    advisories = {k.lower(): v for k, v in known_advisories.items()}
    findings = []
    for name, version in pairs:
        key = f"{name}=={version}".lower()
        message = advisories.get(key) or advisories.get(name.lower())
        if message:
            findings.append(f"{key}: {message}")
    if findings:
        return "critical", "; ".join(findings)
    if not pairs or skipped:
        return "warning", "Не все зависимости удалось проверить."
    return "no_findings", f"Проверен {filename}: обнаружений нет (не гарантирует безопасность)."


def save_security_report(conn: sqlite3.Connection, report: SecurityReport) -> None:
    """Persist a version-bound security report."""
    with conn:
        insert_report(conn, report)


def insert_report(conn: sqlite3.Connection, report: SecurityReport) -> None:
    """Add a report inside the caller's transaction."""
    if not re.fullmatch(r"[0-9a-f]{40}", report.version_ref):
        raise ValueError("A full Git commit SHA is required")
    if report.check_kind not in VALID_CHECK_KINDS:
        raise ValueError(f"Unsupported check_kind: {report.check_kind}")
    if report.status not in VALID_STATUSES:
        raise ValueError(f"Unsupported status: {report.status}")

    conn.execute(
        """
        INSERT INTO security_reports (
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


@dataclass(frozen=True)
class Assessment:
    label: str
    level: str

    @property
    def excluded(self) -> bool:
        return self.level == "critical"


def version_statuses(
    conn: sqlite3.Connection, versions: list[tuple[int, str | None]]
) -> dict[int, tuple[str, bool]]:
    return {key: (value.label, value.excluded)
            for key, value in assessments(conn, versions).items()}


def assessments(
    conn: sqlite3.Connection, versions: list[tuple[int, str | None]]
) -> dict[int, Assessment]:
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


def _summarize(rows: list[sqlite3.Row]) -> Assessment:
    if not rows:
        return Assessment(UNVERIFIED_LABEL, "unverified")

    latest = {}
    completed = {}
    for row in rows:
        key = (row["check_kind"], row["scope"])
        latest.setdefault(key, row)
        if row["status"] in ("critical", "no_findings"):
            completed.setdefault(key, row)

    # An interrupted recheck cannot clear a previous critical finding.
    for row in completed.values():
        if row["status"] == "critical":
            return Assessment(f"Исключён ({row['scope']}, {row['checked_at']}): {row['summary']}", "critical")

    labels = {"error": "Ошибка проверки", "warning": "Предупреждение",
              "no_findings": "Проверено"}
    parts = [
        f"{labels[row['status']]} ({row['scope']}, {row['checked_at']}): {row['summary']}"
        for row in latest.values()
    ]
    levels = {row["status"] for row in latest.values()}
    level = next(value for value in ("error", "warning", "no_findings") if value in levels)
    return Assessment(" | ".join(parts), level)
