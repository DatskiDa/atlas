"""Server-rendered HTML page routes for the Atlas web interface."""

from __future__ import annotations

import sqlite3
from dataclasses import asdict
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

from atlas import discovery, feed, security, storage
from atlas.web.components import (
    BOOKMARK_SVG,
    CHEVRON_SVG,
    CLOSE_SVG,
    EXT_SVG,
    SEARCH_SVG,
    render_row_html,
    render_shell,
    render_sparkline,
)
from atlas.web.formatting import (
    CATEGORY_LABELS,
    LANG_COLORS,
    clean_display_description,
    esc,
    fmt_int,
    human_utc_datetime,
    short_ru_date,
    validate_date_param,
)
from atlas.web.monitor import render_status_page


def register_page_routes(
    app: FastAPI,
    open_conn: Callable[[], sqlite3.Connection],
    get_status: Callable[[], dict[str, Any]],
    *,
    public_demo: bool = False,
) -> None:
    """Register HTML page routes (/, /project/{repo_id}, /monitor, /status) on app."""

    @app.get("/", response_class=HTMLResponse)
    def index_page(
        date: str | None = Query(default=None),
        category: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ) -> str:
        target = validate_date_param(date)
        conn = open_conn()
        try:
            dates = storage.list_available_dates(conn)
            effective_date = target or (dates[0] if dates else None)
            daily = (
                feed.read_daily_feed(conn, effective_date, category=category or None)
                if effective_date
                else feed.DailyFeed(target_date="нет данных", new_finds=[], growing=[])
            )
            catalog_total, cat_counts, lang_counts = storage.catalog_counts(conn)
            sys_totals = storage.fetch_system_status(conn)["totals"]
        finally:
            conn.close()

        date_options = "".join(
            f'<option value="{esc(d)}"{" selected" if d == effective_date else ""}>{esc(short_ru_date(d, year=True))}</option>'
            for d in dates
        ) or '<option value="">Нет дат</option>'

        topbar_right = f"""
        <form id="top-form" method="get" action="/" role="search" style="display:contents;">
          <label for="search-input" class="visually-hidden">Поиск проектов</label>
          <div class="search-box">
            {SEARCH_SVG}
            <input id="search-input" name="q" type="search" value="{esc(q or '', fallback='')}"
                   placeholder="Поиск проектов">
            <kbd class="kbd-hint" aria-hidden="true">/</kbd>
          </div>
          <label for="date-select" class="visually-hidden">День UTC</label>
          <select id="date-select" class="ctrl-select" name="date" onchange="this.form.submit()">{date_options}</select>
          <label for="sort-select" class="visually-hidden">Сортировка</label>
          <select id="sort-select" class="ctrl-select">
            <option value="default">По отбору</option>
            <option value="delta">По росту 24ч</option>
            <option value="stars">По звёздам</option>
            <option value="created">По новизне</option>
          </select>
        </form>
        """

        active_cat = category or ""
        cat_nav_html = (
            f'<li><button type="button" class="nav-item js-cat" data-cat="" '
            f'aria-pressed="{"true" if not active_cat else "false"}">'
            f'<span>Все категории</span><span class="nav-count">{fmt_int(catalog_total)}</span></button></li>'
            + "".join(
                f'<li><button type="button" class="nav-item js-cat" data-cat="{esc(c)}" '
                f'aria-pressed="{"true" if active_cat == c else "false"}">'
                f'<span>{esc(CATEGORY_LABELS.get(c, c))}</span>'
                f'<span class="nav-count">{cat_counts.get(c, 0)}</span></button></li>'
                for c in discovery.CATEGORY_NAMES
            )
        )

        lang_nav_html = (
            '<li><button type="button" class="nav-item js-lang" data-lang="" aria-pressed="true">'
            f'<span>Все языки</span><span class="nav-count">{fmt_int(catalog_total)}</span></button></li>'
            + "".join(
                f'<li><button type="button" class="nav-item js-lang" data-lang="{esc(lg)}" aria-pressed="false">'
                f'<span class="nav-left"><span class="lang-dot" style="background:{LANG_COLORS.get(lg.lower(), "#888")}" aria-hidden="true"></span>{esc(lg)}</span>'
                f'<span class="nav-count">{cnt}</span></button></li>'
                for lg, cnt in sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            )
        )

        new_block = (
            f'<ul class="registry" id="list-new">'
            + "".join(
                render_row_html(asdict(i), section_kind="new", target_date=daily.target_date)
                for i in daily.new_finds
            )
            + "</ul>"
            if daily.new_finds
            else '<div class="quiet-empty"><span>Новые находки — за выбранный день нет записей</span><span>0</span></div>'
        )

        growing_block = (
            f'<ul class="registry" id="list-growing">'
            + "".join(
                render_row_html(asdict(i), section_kind="growing", target_date=daily.target_date)
                for i in daily.growing
            )
            + "</ul>"
            if daily.growing
            else '<div class="quiet-empty"><span>Растущие за 24ч — пока нет данных (нужно ≥ 2 соседних дней UTC)</span><span>0</span></div>'
        )

        total_daily = len(daily.new_finds) + len(daily.growing)
        latest_obs = esc(human_utc_datetime(sys_totals.get("latest_observed_at")))

        main_html = f"""
        <div class="workspace">
          <button id="filter-toggle" type="button" class="ctrl-btn" aria-expanded="false" aria-controls="filters">Разделы и фильтры {CHEVRON_SVG}</button>
          <aside id="filters" class="sidebar" aria-label="Навигация и фильтры">
            <div class="sidebar-section">
              <button type="button" class="nav-group-toggle js-group-toggle" data-group="views" aria-expanded="true" aria-controls="group-views">
                <span>Разделы</span>{CHEVRON_SVG}
              </button>
              <ul class="nav-list" id="group-views">
                <li><button type="button" class="nav-item js-view" data-view="overview" aria-pressed="true"><span>Обзор дня</span><span class="nav-count">{total_daily}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="new" aria-pressed="false"><span>Новые находки</span><span class="nav-count">{len(daily.new_finds)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="growing" aria-pressed="false"><span>Растущие</span><span class="nav-count">{len(daily.growing)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="catalog" aria-pressed="false"><span>Весь каталог</span><span class="nav-count">{fmt_int(catalog_total)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="saved" aria-pressed="false"><span>Закладки</span><span class="nav-count" id="saved-count">0</span></button></li>
                <li><a class="nav-item" href="/monitor"><span>Atlas Monitor</span><span class="nav-count">{sys_totals['runs']}</span></a></li>
              </ul>
            </div>

            <div class="sidebar-section">
              <button type="button" class="nav-group-toggle js-group-toggle" data-group="categories" aria-expanded="true" aria-controls="group-categories">
                <span>Категории</span>{CHEVRON_SVG}
              </button>
              <ul class="nav-list" id="group-categories">{cat_nav_html}</ul>
            </div>

            <div class="sidebar-section">
              <button type="button" class="nav-group-toggle js-group-toggle" data-group="languages" aria-expanded="true" aria-controls="group-languages">
                <span>Языки</span>{CHEVRON_SVG}
              </button>
              <ul class="nav-list" id="group-languages">{lang_nav_html}</ul>
            </div>
          </aside>

          <main id="main-content" tabindex="-1">
            <div class="content-head">
              <h1>
                <span id="view-title">Обзор дня</span>
                <span class="day-summary">{esc(short_ru_date(daily.target_date))} · <span id="visible-summary">{fmt_int(catalog_total)} в каталоге</span></span>
              </h1>
              <div class="head-actions" id="saved-export-bar" hidden>
                <button type="button" class="ctrl-btn" id="export-md">Экспорт Markdown</button>
                <button type="button" class="ctrl-btn" id="export-json">Экспорт JSON</button>
              </div>
            </div>

            <section class="section-block" id="sec-new">
              <div class="section-bar"><h2>Новые находки</h2><span id="cnt-new">{len(daily.new_finds)}</span></div>
              {new_block}
            </section>

            <section class="section-block" id="sec-growing">
              <div class="section-bar"><h2>Растущие проекты</h2><span id="cnt-growing">{len(daily.growing)}</span></div>
              {growing_block}
            </section>

            <section class="section-block" id="sec-catalog" hidden>
              <div class="section-bar"><h2 id="sec-catalog-title">Весь каталог</h2><span id="cnt-catalog">{fmt_int(catalog_total)}</span></div>
              <nav class="pager" aria-label="Страницы каталога">
                <span id="page-info" role="status"></span>
                <button class="ctrl-btn" type="button" id="page-prev" disabled>← Назад</button>
                <button class="ctrl-btn" type="button" id="page-next" disabled>Далее →</button>
              </nav>
              <ul class="registry" id="list-catalog"></ul>
            </section>
          </main>
        </div>

        <div class="drawer-backdrop" id="peek-backdrop"></div>
        <aside class="peek-drawer" id="peek-drawer" aria-label="Карточка проекта" aria-hidden="true">
          <div class="drawer-top">
            <a class="ctrl-btn" id="peek-page-link" href="/">Страница проекта</a>
            <div class="drawer-top-actions">
              <a class="ctrl-btn" id="peek-gh-link" href="https://github.com" target="_blank" rel="noopener noreferrer">GitHub {EXT_SVG}</a>
              <button type="button" class="icon-btn" id="peek-close" aria-label="Закрыть панель">{CLOSE_SVG}</button>
            </div>
          </div>
          <div class="drawer-body" id="peek-body"></div>
        </aside>

        <script src="/static/catalog.js"></script>
        """
        if public_demo:
            main_html = '<div class="demo-note">Демоверсия · снимок каталога на ' + esc(dates[0] if dates else None) + '</div>' + main_html
        return render_shell("Лента", topbar_right, main_html, footer_meta=f"· последний снимок {latest_obs}")

    @app.get("/project/{repo_id}", response_class=HTMLResponse)
    def project_page(repo_id: int) -> str:
        conn = open_conn()
        try:
            detail = storage.fetch_project_detail(conn, repo_id)
            if detail is None:
                raise HTTPException(status_code=404, detail="Repository not found")
            sha = detail["commit_sha"] if isinstance(detail.get("commit_sha"), str) else None
            sec_label, _excluded = security.version_statuses(conn, [(repo_id, sha)])[repo_id]
        finally:
            conn.close()

        full_name = esc(detail["full_name"])
        desc = esc(clean_display_description(detail.get("description"), max_len=None))
        topics = feed._parse_topics(detail.get("topics"))
        topics_text = ", ".join(topics) if topics else "не указаны"
        history_list = detail["history"]
        reports_list = detail["security_reports"]

        history_rows = "".join(
            f"""<tr>
              <td data-label="День UTC">{esc(short_ru_date(h['obs_day'], year=True))}</td>
              <td data-label="Звёзды">{fmt_int(h['stars'])}</td>
              <td data-label="Имя на дату">{esc(h['observed_full_name'])}</td>
              <td data-label="Обновление кода">{esc(human_utc_datetime(h['pushed_at']))}</td>
            </tr>"""
            for h in history_list
        )

        report_rows = "".join(
            f"""<tr>
              <td data-label="Дата UTC">{esc(r['checked_at'])}</td>
              <td data-label="Тип">{esc(r['check_kind'])}</td>
              <td data-label="Охват">{esc(r['scope'])}</td>
              <td data-label="Версия / SHA">{esc(r['version_ref'])}</td>
              <td data-label="Статус">{esc(r['status'])}</td>
              <td data-label="Итог">{esc(r['summary'])}</td>
            </tr>"""
            for r in reports_list
        ) or '<tr><td colspan="6">Отчётов безопасности пока нет.</td></tr>'

        topbar_right = f'<a class="ctrl-btn" href="/">← К ленте</a><a class="ctrl-btn" href="{esc(detail["html_url"])}" target="_blank" rel="noopener noreferrer">GitHub {EXT_SVG}</a>'

        main_html = f"""
        <main id="main-content" tabindex="-1" style="max-width:1120px;width:100%;margin-inline:auto;padding:1.5rem 1.25rem;flex:1;">
          <div class="content-head" style="margin-bottom:0.4rem;">
            <h1 class="project-title">{full_name}</h1>
            <button type="button" class="ctrl-btn js-save-btn" data-repo-id="{repo_id}" aria-pressed="false">
              {BOOKMARK_SVG}<span class="js-save-text">В закладки</span>
            </button>
          </div>
          <p style="margin:0 0 1.25rem;color:var(--ink-secondary);font-size:0.92rem;max-width:74ch;">{desc}</p>

          <div class="meta-grid meta-grid-4 project-meta">
            <div class="meta-cell"><div class="meta-label">Звёзды</div><div class="meta-val">{fmt_int(detail['stars'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Язык</div><div class="meta-val">{esc(detail.get('language'))}</div></div>
            <div class="meta-cell"><div class="meta-label">Категория</div><div class="meta-val">{esc(CATEGORY_LABELS.get(detail.get('category'), detail.get('category')))}</div></div>
            <div class="meta-cell"><div class="meta-label">Лицензия</div><div class="meta-val">{esc(detail.get('license_spdx'))}</div></div>
            <div class="meta-cell"><div class="meta-label">Создан на GitHub</div><div class="meta-val">{esc(short_ru_date(detail.get('created_at'), year=True))}</div></div>
            <div class="meta-cell"><div class="meta-label">Впервые в Atlas</div><div class="meta-val">{esc(short_ru_date(detail.get('first_seen_day'), year=True))}</div></div>
            <div class="meta-cell"><div class="meta-label">Теги</div><div class="meta-val">{esc(topics_text)}</div></div>
            <div class="meta-cell"><div class="meta-label">Статус проверки</div><div class="meta-val">{esc(sec_label)}</div></div>
          </div>

          <div class="section-bar"><h2>История наблюдений</h2><span>{len(history_list)} дн.</span></div>
          {render_sparkline(history_list)}
          <div tabindex="0" role="region" aria-labelledby="hist-cap" class="table-wrapper">
            <table class="data-table">
              <caption id="hist-cap">Дневные снимки звёзд (UTC)</caption>
              <thead>
                <tr>
                  <th scope="col">День UTC</th>
                  <th scope="col">Звёзды</th>
                  <th scope="col">Имя на дату</th>
                  <th scope="col">Обновление кода</th>
                </tr>
              </thead>
              <tbody>{history_rows}</tbody>
            </table>
          </div>

          <div class="section-bar"><h2>Отчёты безопасности</h2><span>{len(reports_list)}</span></div>
          <div tabindex="0" role="region" aria-labelledby="sec-cap" class="table-wrapper">
            <table class="data-table">
              <caption id="sec-cap">Проверки, привязанные к SHA коммита (отсутствие находок не гарантирует безопасность)</caption>
              <thead>
                <tr>
                  <th scope="col">Дата UTC</th>
                  <th scope="col">Тип</th>
                  <th scope="col">Охват</th>
                  <th scope="col">Версия / SHA</th>
                  <th scope="col">Статус</th>
                  <th scope="col">Итог</th>
                </tr>
              </thead>
              <tbody>{report_rows}</tbody>
            </table>
          </div>
        </main>
        <script src="/static/project.js"></script>
        """
        return render_shell(str(detail["full_name"]), topbar_right, main_html)

    @app.get("/monitor", response_class=HTMLResponse)
    @app.get("/status", response_class=HTMLResponse)
    def status_page() -> str:
        return render_status_page(get_status())
