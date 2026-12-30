"""Reusable HTML and SVG components for the Atlas web interface."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from atlas.web.formatting import (
    CATEGORY_LABELS,
    LANG_COLORS,
    clean_display_description,
    esc,
    fmt_int,
    short_ru_date,
    short_security_label,
)

BOOKMARK_SVG = (
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
    '<path d="M6 3h12a1 1 0 0 1 1 1v17l-7-4-7 4V4a1 1 0 0 1 1-1z"/>'
    "</svg>"
)

SEARCH_SVG = (
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
    '<circle cx="11" cy="11" r="7.5"/>'
    '<path d="m20 20-3.8-3.8"/>'
    "</svg>"
)

EXT_SVG = (
    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
    '<path d="M7 17 17 7M9 7h8v8"/>'
    "</svg>"
)

THEME_SVG = (
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
    '<circle cx="12" cy="12" r="4.5"/>'
    '<path d="M12 2v2.2M12 19.8V22M4.93 4.93l1.6 1.6M17.47 17.47l1.6 1.6M2 12h2.2M19.8 12H22M4.93 19.07l1.6-1.6M17.47 6.53l1.6-1.6"/>'
    "</svg>"
)

STAR_SVG = (
    '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.8" aria-hidden="true">'
    '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3 6.4 20.2l1.1-6.2L3 9.6l6.2-.9Z"/>'
    "</svg>"
)

CLOSE_SVG = (
    '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.8" aria-hidden="true">'
    '<path d="M18 6 6 18M6 6l12 12"/>'
    "</svg>"
)

CHEVRON_SVG = (
    '<svg class="nav-chevron" width="12" height="12" viewBox="0 0 24 24" '
    'fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">'
    '<path d="m6 9 6 6 6-6"/></svg>'
)


def render_shell(title: str, topbar_right: str, main_html: str, footer_meta: str = "") -> str:
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{esc(title)} · Atlas</title>
  <script src="/static/theme-init.js"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="/static/atlas.css">
</head>
<body>
  <a href="#main-content" class="skip-link visually-hidden">Перейти к содержимому</a>
  <header class="topbar">
    <div class="topbar-inner">
      <div style="display:flex;align-items:center;gap:0.65rem;flex-shrink:0;">
        <a class="brand" href="/"><svg width="28" height="28" viewBox="0 0 28 28" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" aria-hidden="true"><path d="M2 6l8-3 8 3 8-3v19l-8 3-8-3-8 3zM10 3v19m8-16v19"/><path d="M5 17l5-6 8 4 5-6"/></svg>Atlas</a>
        <button {"hidden" if title != "Лента" else ""} type="button" class="ctrl-btn" id="auto-translate-toggle" aria-pressed="false" title="Автоперевод описаний на русский">Перевод</button>
      </div>
      <div class="topbar-controls">
        {topbar_right}
        <div class="accent-wrap">
          <button type="button" class="accent-dot-btn" id="accent-btn" aria-expanded="false" aria-label="Выбрать цвет акцента" title="Цвет акцента">
            <span class="accent-swatch-dot" aria-hidden="true"></span>
          </button>
          <div class="accent-popover" id="accent-popover" role="group" aria-label="Цвета акцента" hidden>
            <button type="button" class="swatch-opt" data-accent="red" style="background:#f47067" aria-label="Красный" aria-pressed="false"></button>
            <button type="button" class="swatch-opt" data-accent="amber" style="background:#d4803d" aria-label="Оранжевый" aria-pressed="true"></button>
            <button type="button" class="swatch-opt" data-accent="yellow" style="background:#d29922" aria-label="Жёлтый" aria-pressed="false"></button>
            <button type="button" class="swatch-opt" data-accent="green" style="background:#3fb950" aria-label="Зелёный" aria-pressed="false"></button>
            <button type="button" class="swatch-opt" data-accent="cyan" style="background:#39c5cf" aria-label="Голубой" aria-pressed="false"></button>
            <button type="button" class="swatch-opt" data-accent="blue" style="background:#58a6ff" aria-label="Синий" aria-pressed="false"></button>
            <button type="button" class="swatch-opt" data-accent="violet" style="background:#a371f7" aria-label="Фиолетовый" aria-pressed="false"></button>
          </div>
        </div>
        <button type="button" class="ctrl-btn" id="theme-toggle" aria-label="Переключить тему">
          {THEME_SVG}<span id="theme-label">Тема</span>
        </button>
      </div>
    </div>
  </header>
  {main_html}
  <footer class="site-footer">
    <div class="footer-inner">
      <span>Atlas · SQLite read-only {footer_meta}</span>
      <span><a href="/monitor">Atlas Monitor</a> · <a href="/api/feed">JSON API</a> · <a href="/docs">OpenAPI</a></span>
    </div>
  </footer>
  <script src="/static/theme.js"></script>
</body>
</html>"""


def render_sparkline(history: list[dict[str, Any]]) -> str:
    if len(history) < 2:
        return (
            '<div class="quiet-empty" style="margin-bottom:1rem;">'
            "<span>Для графика нужны снимки за два разных дня</span>"
            f"<span>Снимков: {len(history)}</span></div>"
        )
    values = [int(h["stars"]) for h in history]
    min_v, max_v = min(values), max(values)
    span = max(1, max_v - min_v)
    width, height, pad_l, pad_r, pad_y = 640, 148, 76, 20, 24
    plot_w = width - pad_l - pad_r
    plot_h = height - 2 * pad_y
    dates = [datetime.fromisoformat(str(h["obs_day"])) for h in history]
    step_x = plot_w / max(1, (dates[-1] - dates[0]).days)
    coords: list[tuple[float, float]] = []
    for idx, val in enumerate(values):
        x = pad_l + (dates[idx] - dates[0]).days * step_x
        y = height - pad_y - ((val - min_v) / span) * plot_h
        coords.append((x, y))
    polyline = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    segments = []
    for idx, point in enumerate(polyline.split()):
        if not idx or (dates[idx] - dates[idx - 1]).days > 1:
            segments.append([])
        segments[-1].append(point)
    lines = "".join(
        f'<polyline fill="none" stroke="var(--accent)" stroke-width="2" points="{" ".join(segment)}"/>'
        for segment in segments
    )
    dots = "".join(
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="var(--ink)"/>'
        for x, y in coords
    )
    first_day = esc(history[0]["obs_day"])
    last_day = esc(history[-1]["obs_day"])
    return f"""
    <div class="chart-panel">
      <svg role="img" aria-label="Динамика звёзд с {first_day} по {last_day}"
           viewBox="0 0 {width} {height}" width="100%" height="148">
        <line x1="{pad_l}" y1="{pad_y}" x2="{width - pad_r}" y2="{pad_y}" stroke="var(--border)" stroke-dasharray="3 3"/>
        <line x1="{pad_l}" y1="{height - pad_y}" x2="{width - pad_r}" y2="{height - pad_y}" stroke="var(--border)"/>
        <text x="{pad_l - 8}" y="{pad_y + 4}" text-anchor="end" fill="var(--muted)" font-size="12" font-family="monospace">{fmt_int(max_v)}</text>
        <text x="{pad_l - 8}" y="{height - pad_y + 4}" text-anchor="end" fill="var(--muted)" font-size="12" font-family="monospace">{fmt_int(min_v)}</text>
        <text x="{pad_l}" y="{height - 4}" text-anchor="start" fill="var(--muted)" font-size="12" font-family="monospace">{first_day}</text>
        <text x="{width - pad_r}" y="{height - 4}" text-anchor="end" fill="var(--muted)" font-size="12" font-family="monospace">{last_day}</text>
        {lines}
        <path d="M{coords[-1][0]} {pad_y-8}v{plot_h+16}" stroke="var(--accent)" stroke-dasharray="2 3"/>
        {dots}
      </svg>
    </div>"""


def render_row_html(item: dict[str, Any], *, section_kind: str = "catalog", target_date: str = "") -> str:
    repo_id = int(item["repo_id"])
    raw_full_name = str(item["full_name"])
    if "/" in raw_full_name:
        owner_raw, name_raw = raw_full_name.split("/", 1)
        title_inner = (
            f'<span class="repo-owner">{esc(owner_raw)}/</span>'
            f'<span class="repo-name">{esc(name_raw)}</span>'
        )
    else:
        title_inner = f'<span class="repo-name">{esc(raw_full_name)}</span>'

    full_name_esc = esc(raw_full_name)
    cleaned_desc_raw = clean_display_description(item.get("description"), max_len=140)
    cleaned_desc = esc(cleaned_desc_raw)
    ru_raw = item.get("description_ru")
    ru_desc_esc = (
        esc(clean_display_description(ru_raw, max_len=140), fallback="")
        if isinstance(ru_raw, str) and ru_raw.strip()
        else ""
    )
    stars_val = int(item.get("stars") or 0)
    stars_fmt = fmt_int(stars_val)
    delta = item.get("stars_delta")
    delta_val = int(delta) if delta is not None else 0

    reason_badge = ""
    if section_kind == "new":
        reason_badge = f'<span class="reason-badge">Впервые · {esc(short_ru_date(target_date))}</span>'
    elif section_kind == "growing" and delta is not None:
        reason_badge = f'<span class="reason-badge">+{delta_val} ★ / 24ч</span>'

    cat_raw = str(item.get("category") or "")
    cat_html = (
        f'<span class="cat-tag">{esc(CATEGORY_LABELS.get(cat_raw, cat_raw))}</span>'
        if cat_raw
        else ""
    )

    lang_raw = str(item.get("language") or "")
    lang_color = LANG_COLORS.get(lang_raw.lower(), "#888888")
    lang_html = (
        f'<span class="lang-tag"><span class="lang-dot" style="background:{lang_color}" aria-hidden="true"></span>{esc(lang_raw)}</span>'
        if lang_raw
        else ""
    )

    sec_short, sec_cls = short_security_label(str(item.get("security_level") or ""))
    url = esc(item.get("html_url"))
    created_raw = str(item.get("created_at") or item.get("first_seen_day") or "")
    search_blob = esc(
        " ".join(
            str(item.get(k) or "")
            for k in ("full_name", "description", "language", "category")
        ).lower()
    )

    return f"""
    <li class="feed-row"
        data-repo-id="{repo_id}"
        data-full-name="{full_name_esc}"
        data-url="{url}"
        data-stars="{stars_val}"
        data-delta="{delta_val}"
        data-created="{esc(created_raw, fallback='')}"
        data-category="{esc(cat_raw, fallback='')}"
        data-language="{esc(lang_raw, fallback='')}"
        data-desc-orig="{cleaned_desc}"
        data-desc-ru="{ru_desc_esc}"
        data-search="{search_blob}">
      <div class="row-line1">
        <div class="row-meta-left">
          <h3 class="repo-title"><a class="js-repo-link" href="/project/{repo_id}">{title_inner}</a></h3>
          <div class="row-facts">{cat_html}
          {lang_html}
          <span class="{sec_cls}"><span class="sec-dot" aria-hidden="true"></span>{esc(sec_short)}</span></div>
        </div>
        <div class="row-meta-right">
          {reason_badge}
          <span class="stars-num">{STAR_SVG}{stars_fmt}</span>
          <button type="button" class="icon-btn is-save js-save-btn"
                  data-repo-id="{repo_id}"
                  aria-pressed="false"
                  aria-label="Сохранить {full_name_esc}">
            {BOOKMARK_SVG}
          </button>
          <a class="icon-btn js-ext-link" href="{url}" target="_blank" rel="noopener noreferrer"
             aria-label="Открыть {full_name_esc} на GitHub">
            {EXT_SVG}
          </a>
        </div>
      </div>
      <p class="row-line2">{cleaned_desc}</p>
    </li>"""
