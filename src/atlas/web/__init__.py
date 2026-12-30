"""FastAPI web application package for Atlas."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from atlas import storage
from atlas.web.api import register_api_routes
from atlas.web.components import render_sparkline as _render_sparkline
from atlas.web.formatting import clean_display_description, translate_text_to_ru
from atlas.web.pages import register_page_routes

DEFAULT_DB_PATH = Path("data") / "atlas.db"

__all__ = [
    "DEFAULT_DB_PATH",
    "_render_sparkline",
    "clean_display_description",
    "create_app",
    "translate_text_to_ru",
]


def create_app(
    db_path: Path | str = DEFAULT_DB_PATH,
    *,
    public_demo: bool = False,
    translator: Callable[[str], str] | None = None,
) -> FastAPI:
    """Create a read-only FastAPI application backed by Atlas SQLite storage."""
    app = FastAPI(title="Atlas", version="0.6.0")
    static_dir = Path(__file__).resolve().parents[1] / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    actual_translator = translator or translate_text_to_ru

    def _open_conn() -> sqlite3.Connection:
        conn = storage.connect(db_path)
        storage.init_db(conn)
        return conn

    get_status = register_api_routes(
        app,
        _open_conn,
        actual_translator,
        public_demo=public_demo,
    )
    register_page_routes(
        app,
        _open_conn,
        get_status,
        public_demo=public_demo,
    )
    return app
