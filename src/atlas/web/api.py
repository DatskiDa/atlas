"""JSON API routes for the Atlas FastAPI application."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException, Query

from atlas import feed, security, storage
from atlas.web.components import render_row_html
from atlas.web.formatting import clean_display_description, validate_date_param


def annotate_projects(conn: sqlite3.Connection, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    statuses = security.assessments(
        conn,
        [(int(r["repo_id"]), r["commit_sha"] if isinstance(r["commit_sha"], str) else None) for r in rows],
    )
    projects = []
    for row in rows:
        assessment = statuses[int(row["repo_id"])]
        if assessment.excluded:
            continue
        item = dict(row)
        item["security_status"] = assessment.label
        item["security_level"] = assessment.level
        item["topics"] = list(feed._parse_topics(item.get("topics")))
        projects.append(item)
    return projects


def register_api_routes(
    app: FastAPI,
    open_conn: Callable[[], sqlite3.Connection],
    actual_translator: Callable[[str], str],
    *,
    public_demo: bool = False,
) -> Callable[[], dict[str, Any]]:
    """Register JSON API endpoints on app and return the status handler for reuse."""

    @app.get("/api/dates")
    def api_dates() -> dict[str, list[str]]:
        conn = open_conn()
        try:
            return {"dates": storage.list_available_dates(conn)}
        finally:
            conn.close()

    @app.get("/api/monitor")
    @app.get("/api/status")
    def api_status() -> dict[str, Any]:
        conn = open_conn()
        try:
            conn.execute("BEGIN")
            return {**storage.fetch_system_status(conn), **storage.monitor_stats(conn)}
        finally:
            conn.close()

    @app.get("/api/feed")
    def api_feed(
        date: str | None = Query(default=None),
        category: str | None = Query(default=None),
    ) -> dict[str, Any]:
        target = validate_date_param(date)
        conn = open_conn()
        try:
            dates = storage.list_available_dates(conn)
            effective_date = target or (dates[0] if dates else None)
            if effective_date is None:
                return {"target_date": None, "available_dates": [], "new_finds": [], "growing": []}
            daily = feed.read_daily_feed(conn, effective_date, category=category or None)
            return {
                "target_date": daily.target_date,
                "available_dates": dates,
                "new_finds": [asdict(i) for i in daily.new_finds],
                "growing": [asdict(i) for i in daily.growing],
            }
        finally:
            conn.close()

    @app.post("/api/catalog/page")
    def catalog_page(
        saved_ids: list[int] | None = None,
        page: int = Query(1, ge=1),
        size: int = Query(25, ge=1, le=100),
        q: str = "",
        category: str = "",
        language: str = "",
        sort: Literal["default", "stars", "created", "delta"] = "default",
    ) -> dict[str, Any]:
        conn = open_conn()
        try:
            # Keep totals, page boundaries and security labels on one snapshot.
            conn.execute("BEGIN")
            rows, total, page, pages = storage.catalog_page(
                conn, query=q, category=category, language=language, saved_ids=saved_ids,
                sort=sort, page=page, size=size,
            )
            rows = annotate_projects(conn, rows)
        finally:
            conn.close()
        return {"page": page, "pages": pages, "total": total, "size": size,
                "html": "".join(render_row_html(row) for row in rows)}

    @app.get("/api/projects")
    def api_projects(
        q: str | None = Query(default=None),
        category: str | None = Query(default=None),
        language: str | None = Query(default=None),
    ) -> dict[str, Any]:
        conn = open_conn()
        try:
            rows = storage.fetch_catalog(conn, query=q, category=category, language=language)
            projects = annotate_projects(conn, rows)
            return {"total": len(projects), "projects": projects}
        finally:
            conn.close()

    @app.get("/api/projects/{repo_id}")
    def api_project_detail(repo_id: int) -> dict[str, Any]:
        conn = open_conn()
        try:
            detail = storage.fetch_project_detail(conn, repo_id)
            if detail is None:
                raise HTTPException(status_code=404, detail="Repository not found")
            sha = detail["commit_sha"] if isinstance(detail.get("commit_sha"), str) else None
            assessment = security.assessments(conn, [(repo_id, sha)])[repo_id]
            detail["security_status"] = assessment.label
            detail["security_level"] = assessment.level
            detail["clean_description"] = clean_display_description(detail.get("description"), max_len=None)
            detail["excluded_from_feed"] = assessment.excluded
            detail["topics"] = list(feed._parse_topics(detail.get("topics")))
            return detail
        finally:
            conn.close()

    @app.post("/api/projects/{repo_id}/translate")
    def api_translate_project(repo_id: int) -> dict[str, Any]:
        if public_demo:
            raise HTTPException(status_code=403, detail="Перевод отключён в демоверсии")
        conn = open_conn()
        try:
            detail = storage.fetch_project_detail(conn, repo_id)
            if detail is None:
                raise HTTPException(status_code=404, detail="Repository not found")
            existing = detail.get("description_ru")
            if isinstance(existing, str) and existing.strip():
                return {"repo_id": repo_id, "description_ru": existing, "cached": True}

            source = clean_display_description(detail.get("description"), max_len=None)
            if source == "Без описания":
                return {"repo_id": repo_id, "description_ru": source, "cached": True}

            try:
                translated = actual_translator(source)
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc

            storage.save_description_translation(conn, repo_id, translated)
            return {"repo_id": repo_id, "description_ru": translated, "cached": False}
        finally:
            conn.close()

    return api_status
