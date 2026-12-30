"""FastAPI web application for Atlas Stage 6 (25-point Linear/Vercel design brief)."""

from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from atlas import discovery, feed, security, storage

DEFAULT_DB_PATH = Path("data") / "atlas.db"

_BOOKMARK_SVG = (
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
    '<path d="M6 3h12a1 1 0 0 1 1 1v17l-7-4-7 4V4a1 1 0 0 1 1-1z"/>'
    "</svg>"
)

_SEARCH_SVG = (
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
    '<circle cx="11" cy="11" r="7.5"/>'
    '<path d="m20 20-3.8-3.8"/>'
    "</svg>"
)

_EXT_SVG = (
    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
    '<path d="M7 17 17 7M9 7h8v8"/>'
    "</svg>"
)

_THEME_SVG = (
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.75" aria-hidden="true">'
    '<circle cx="12" cy="12" r="4.5"/>'
    '<path d="M12 2v2.2M12 19.8V22M4.93 4.93l1.6 1.6M17.47 17.47l1.6 1.6M2 12h2.2M19.8 12H22M4.93 19.07l1.6-1.6M17.47 6.53l1.6-1.6"/>'
    "</svg>"
)

_STAR_SVG = (
    '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.8" aria-hidden="true">'
    '<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2L12 17.3 6.4 20.2l1.1-6.2L3 9.6l6.2-.9Z"/>'
    "</svg>"
)


_CLOSE_SVG = (
    '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="1.8" aria-hidden="true">'
    '<path d="M18 6 6 18M6 6l12 12"/>'
    "</svg>"
)

_LANG_COLORS: dict[str, str] = {
    "python": "#3572A5",
    "rust": "#DEA584",
    "go": "#00ADD8",
    "typescript": "#3178C6",
    "javascript": "#E5C643",
    "c#": "#178600",
    "kotlin": "#A97BFF",
    "html": "#E34C26",
    "c++": "#F34B7D",
}

_CATEGORY_LABELS: dict[str, str] = {
    "ai": "AI",
    "python": "Python",
    "automation": "Automation",
    "alternatives": "Self-Hosted",
    "data": "Data Engineering",
    "devtools": "Developer Tools",
    "security": "Security",
    "databases": "Databases",
}

_MONTHS_RU = (
    "",
    "янв",
    "фев",
    "мар",
    "апр",
    "мая",
    "июн",
    "июл",
    "авг",
    "сен",
    "окт",
    "ноя",
    "дек",
)

# Matches surrogate/astral emoji ranges and dingbats/variation selectors while keeping Cyrillic/CJK/ASCII
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200D"
    "]+",
    flags=re.UNICODE,
)
_SPONSOR_TAIL_RE = re.compile(
    r"(?:\s*[|·—-]\s*)?(?:sponsored\s+by|backed\s+by|supported\s+by)\b.*$",
    flags=re.IGNORECASE,
)


def clean_display_description(text: str | None, max_len: int | None = 140) -> str:
    """Clean untrusted description: strip control chars, emojis, sponsor tails, and clamp length."""
    if not text:
        return "Без описания"
    cleaned = "".join(ch if (ch.isprintable() and ch not in "\r\n\t") else " " for ch in text)
    cleaned = _EMOJI_RE.sub("", cleaned)
    cleaned = _SPONSOR_TAIL_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split())
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned).strip(" |·—-")
    if not cleaned:
        return "Без описания"
    if max_len is not None and len(cleaned) > max_len:
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def translate_text_to_ru(text: str, timeout: float = 10.0) -> str:
    """Translate a short project description to Russian via a public HTTP endpoint."""
    if not text or not text.strip():
        return "Без описания"
    params = urllib.parse.urlencode(
        {"client": "gtx", "sl": "auto", "tl": "ru", "dt": "t", "q": text[:1000]}
    )
    url = f"https://translate.googleapis.com/translate_a/single?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": "atlas-web/0.6"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise RuntimeError(f"Не удалось выполнить перевод: {exc}") from exc

    if not isinstance(payload, list) or not payload or not isinstance(payload[0], list):
        raise RuntimeError("Неожиданный ответ сервиса перевода.")
    translated = "".join(
        str(chunk[0]) for chunk in payload[0] if isinstance(chunk, list) and chunk and chunk[0]
    ).strip()
    if not translated:
        raise RuntimeError("Сервис перевода вернул пустой результат.")
    return translated


def _short_ru_date(iso_day: str | None, *, year: bool = False) -> str:
    if not iso_day or len(iso_day) < 10:
        return "—"
    try:
        dt = datetime.strptime(iso_day[:10], "%Y-%m-%d")
        return f"{dt.day} {_MONTHS_RU[dt.month]}" + (f" {dt.year}" if year else "")
    except ValueError:
        return iso_day[:10]


def _human_utc_datetime(iso_ts: object) -> str:
    if not isinstance(iso_ts, str) or len(iso_ts) < 10:
        return "нет запусков"
    try:
        if "T" in iso_ts and len(iso_ts) >= 16:
            dt = datetime.strptime(iso_ts[:16], "%Y-%m-%dT%H:%M")
            return f"{dt.day} {_MONTHS_RU[dt.month]} {dt.year}, {dt.strftime('%H:%M')} UTC"
        dt = datetime.strptime(iso_ts[:10], "%Y-%m-%d")
        return f"{dt.day} {_MONTHS_RU[dt.month]} {dt.year}"
    except ValueError:
        return iso_ts


def _short_security_label(level: str) -> tuple[str, str]:
    return {
        "error": ("Ошибка проверки", "sec-tag is-warn"),
        "warning": ("Предупреждение", "sec-tag is-warn"),
        "critical": ("Критическая находка", "sec-tag is-warn"),
        "no_findings": ("Без находок", "sec-tag is-ok"),
    }.get(level, ("Не проверено", "sec-tag"))


def _esc(value: object, fallback: str = "—") -> str:
    if value is None or value == "":
        return fallback
    return html.escape(str(value), quote=True)


def _fmt_int(value: object) -> str:
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "—"


def _validate_date_param(raw: str | None) -> str | None:
    if raw is None or not raw.strip():
        return None
    day = raw.strip()
    try:
        parsed = datetime.strptime(day, "%Y-%m-%d")
        if parsed.date().isoformat() != day:
            raise ValueError
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Date must be YYYY-MM-DD") from exc
    return day


def _render_shell(title: str, topbar_right: str, main_html: str, footer_meta: str = "") -> str:
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{_esc(title)} · Atlas</title>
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
          {_THEME_SVG}<span id="theme-label">Тема</span>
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


def _render_sparkline(history: list[dict[str, Any]]) -> str:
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
    first_day = _esc(history[0]["obs_day"])
    last_day = _esc(history[-1]["obs_day"])
    return f"""
    <div class="chart-panel">
      <svg role="img" aria-label="Динамика звёзд с {first_day} по {last_day}"
           viewBox="0 0 {width} {height}" width="100%" height="148">
        <line x1="{pad_l}" y1="{pad_y}" x2="{width - pad_r}" y2="{pad_y}" stroke="var(--border)" stroke-dasharray="3 3"/>
        <line x1="{pad_l}" y1="{height - pad_y}" x2="{width - pad_r}" y2="{height - pad_y}" stroke="var(--border)"/>
        <text x="{pad_l - 8}" y="{pad_y + 4}" text-anchor="end" fill="var(--muted)" font-size="12" font-family="monospace">{_fmt_int(max_v)}</text>
        <text x="{pad_l - 8}" y="{height - pad_y + 4}" text-anchor="end" fill="var(--muted)" font-size="12" font-family="monospace">{_fmt_int(min_v)}</text>
        <text x="{pad_l}" y="{height - 4}" text-anchor="start" fill="var(--muted)" font-size="12" font-family="monospace">{first_day}</text>
        <text x="{width - pad_r}" y="{height - 4}" text-anchor="end" fill="var(--muted)" font-size="12" font-family="monospace">{last_day}</text>
        {lines}
        <path d="M{coords[-1][0]} {pad_y-8}v{plot_h+16}" stroke="var(--accent)" stroke-dasharray="2 3"/>
        {dots}
      </svg>
    </div>"""


def _render_row_html(item: dict[str, Any], *, section_kind: str = "catalog", target_date: str = "") -> str:
    repo_id = int(item["repo_id"])
    raw_full_name = str(item["full_name"])
    if "/" in raw_full_name:
        owner_raw, name_raw = raw_full_name.split("/", 1)
        title_inner = (
            f'<span class="repo-owner">{_esc(owner_raw)}/</span>'
            f'<span class="repo-name">{_esc(name_raw)}</span>'
        )
    else:
        title_inner = f'<span class="repo-name">{_esc(raw_full_name)}</span>'

    full_name_esc = _esc(raw_full_name)
    cleaned_desc_raw = clean_display_description(item.get("description"), max_len=140)
    cleaned_desc = _esc(cleaned_desc_raw)
    ru_raw = item.get("description_ru")
    ru_desc_esc = _esc(clean_display_description(ru_raw, max_len=140), fallback="") if isinstance(ru_raw, str) and ru_raw.strip() else ""
    stars_val = int(item.get("stars") or 0)
    stars_fmt = _fmt_int(stars_val)
    delta = item.get("stars_delta")
    delta_val = int(delta) if delta is not None else 0

    # Q16: Short technical reason badge in row
    reason_badge = ""
    if section_kind == "new":
        reason_badge = f'<span class="reason-badge">Впервые · {_esc(_short_ru_date(target_date))}</span>'
    elif section_kind == "growing" and delta is not None:
        reason_badge = f'<span class="reason-badge">+{delta_val} ★ / 24ч</span>'

    # Q18: Only Category, Language (dot), Stars/Delta, and Status in row (no license/topics clutter)
    cat_raw = str(item.get("category") or "")
    cat_html = (
        f'<span class="cat-tag">{_esc(_CATEGORY_LABELS.get(cat_raw, cat_raw))}</span>'
        if cat_raw
        else ""
    )

    lang_raw = str(item.get("language") or "")
    lang_color = _LANG_COLORS.get(lang_raw.lower(), "#888888")
    lang_html = (
        f'<span class="lang-tag"><span class="lang-dot" style="background:{lang_color}" aria-hidden="true"></span>{_esc(lang_raw)}</span>'
        if lang_raw
        else ""
    )

    sec_short, sec_cls = _short_security_label(str(item.get("security_level") or ""))
    url = _esc(item.get("html_url"))
    created_raw = str(item.get("created_at") or item.get("first_seen_day") or "")
    search_blob = _esc(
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
        data-created="{_esc(created_raw, fallback='')}"
        data-category="{_esc(cat_raw, fallback='')}"
        data-language="{_esc(lang_raw, fallback='')}"
        data-desc-orig="{cleaned_desc}"
        data-desc-ru="{ru_desc_esc}"
        data-search="{search_blob}">
      <div class="row-line1">
        <div class="row-meta-left">
          <h3 class="repo-title"><a class="js-repo-link" href="/project/{repo_id}">{title_inner}</a></h3>
          <div class="row-facts">{cat_html}
          {lang_html}
          <span class="{sec_cls}"><span class="sec-dot" aria-hidden="true"></span>{_esc(sec_short)}</span></div>
        </div>
        <div class="row-meta-right">
          {reason_badge}
          <span class="stars-num">{_STAR_SVG}{stars_fmt}</span>
          <button type="button" class="icon-btn is-save js-save-btn"
                  data-repo-id="{repo_id}"
                  aria-pressed="false"
                  aria-label="Сохранить {full_name_esc}">
            {_BOOKMARK_SVG}
          </button>
          <a class="icon-btn js-ext-link" href="{url}" target="_blank" rel="noopener noreferrer"
             aria-label="Открыть {full_name_esc} на GitHub">
            {_EXT_SVG}
          </a>
        </div>
      </div>
      <p class="row-line2">{cleaned_desc}</p>
    </li>"""


def _render_monitor(st: dict[str, Any]) -> str:
    public = st["totals"]["public_repositories"]
    fresh = st["fresh"]
    pct = st["success_pct"]
    success = f"{pct:g}% · {st['successes']} из {st['finished']}" if pct is not None else "Нет замера"
    growth = st["growth"]
    today = growth[-1] if growth and growth[-1]["day"] == st["day"] else {}
    peak = growth[-1]["total"] if growth else 1
    bars = "".join(
        f'<div class="growth-day" title="{r["day"]} · всего {r["total"]} · новых {r["added"]} · обновлено {r["updated"]}">'
        f'<span>{_fmt_int(r["total"])}</span>'
        f'<div class="growth-track"><div style="--share:{100*r["total"]/peak:.2f}%"></div></div>'
        f'<span>{r["day"][8:]}.{r["day"][5:7]}</span></div>'
        for r in growth
    ) or "Пока нет снимков"
    stages = {"discovery": "Поиск", "refresh": "Обновление", "publish": "Публикация"}
    attempts = []
    for run in st["attempts"]:
        code = run["exit_code"]
        state = {0: "Успешно", 2: "Частично", None: "В работе"}.get(code, "Ошибка")
        if run["overdue"]:
            state = "Нет завершения"
        duration = f'{run["duration_ms"]/1000:.1f} с' if run["duration_ms"] is not None else "—"
        attempts.append(f"""<tr>
          <td data-label="Начало UTC">{_esc(run['started_at'])}</td>
          <td data-label="Этап">{_esc(stages.get(run['stage']))}</td>
          <td data-label="Длительность">{duration}</td>
          <td data-label="Результат">{state}</td></tr>""")
    history = "".join(attempts) or '<tr><td colspan="4">История появится после следующего ежедневного сбора.</td></tr>'

    def quota(name):
        value = st["quotas"].get(name)
        if not value:
            return "Нет замера"
        if value["Reset"] <= datetime.now(timezone.utc).timestamp():
            return "Замер устарел"
        return f'{_fmt_int(value["Remaining"])} из {_fmt_int(value["Limit"])}'

    cells = [
        ("Снимки сегодня", f"{_fmt_int(fresh)} из {_fmt_int(public)}"),
        ("Без снимка", _fmt_int(public - fresh)),
        ("Новых проектов", _fmt_int(today.get("added", 0))),
        ("Обновлено", _fmt_int(today.get("updated", 0))),
        ("Успешные сборы", success),
        ("Последний снимок", _human_utc_datetime(st["latest_snapshot"])),
        ("GitHub · основные", quota("core")),
        ("GitHub · поиск", quota("search")),
    ]
    metrics = "".join(
        f'<div class="meta-cell"><div class="meta-label">{key}</div><div class="meta-val">{_esc(value)}</div></div>'
        for key, value in cells
    )
    return f"""
      <div class="meta-grid meta-grid-4 monitor-meta">{metrics}</div>
      <div class="coverage" role="img" aria-label="Со снимком {fresh} из {public}"><span style="width:{100*fresh/max(public,1):.3f}%"></span></div>
      <div class="section-bar"><h2>Рост базы</h2><span>Все проекты, включая скрытые</span></div>
      <div class="chart-panel growth-chart{" short-history" if len(growth) <= 5 else ""}">{bars}</div>
      <div class="section-bar"><h2>Ежедневные сборы</h2><span>Последние 30 попыток</span></div>
      <div class="table-wrapper"><table class="data-table">
        <thead><tr><th>Начало UTC</th><th>Последний этап</th><th>Длительность</th><th>Результат</th></tr></thead>
        <tbody>{history}</tbody>
      </table></div>"""


def create_app(
    db_path: Path | str = DEFAULT_DB_PATH,
    *,
    public_demo: bool = False,
    translator: Callable[[str], str] | None = None,
) -> FastAPI:
    """Create a read-only FastAPI application backed by Atlas SQLite storage."""
    app = FastAPI(title="Atlas", version="0.6.0")
    app.mount("/static", StaticFiles(directory=Path(__file__).with_name("static")), name="static")
    actual_translator = translator or translate_text_to_ru

    def _open_conn():
        conn = storage.connect(db_path)
        storage.init_db(conn)
        return conn

    @app.get("/api/dates")
    def api_dates() -> dict[str, list[str]]:
        conn = _open_conn()
        try:
            return {"dates": storage.list_available_dates(conn)}
        finally:
            conn.close()

    @app.get("/api/monitor")
    @app.get("/api/status")
    def api_status() -> dict[str, Any]:
        conn = _open_conn()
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
        target = _validate_date_param(date)
        conn = _open_conn()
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

    def annotate_projects(conn, rows):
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
        conn = _open_conn()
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
                "html": "".join(_render_row_html(row) for row in rows)}

    @app.get("/api/projects")
    def api_projects(
        q: str | None = Query(default=None),
        category: str | None = Query(default=None),
        language: str | None = Query(default=None),
    ) -> dict[str, Any]:
        conn = _open_conn()
        try:
            rows = storage.fetch_catalog(conn, query=q, category=category, language=language)
            projects = annotate_projects(conn, rows)
            return {"total": len(projects), "projects": projects}
        finally:
            conn.close()

    @app.get("/api/projects/{repo_id}")
    def api_project_detail(repo_id: int) -> dict[str, Any]:
        conn = _open_conn()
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
        conn = _open_conn()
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

    @app.get("/", response_class=HTMLResponse)
    def index_page(
        date: str | None = Query(default=None),
        category: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ) -> str:
        target = _validate_date_param(date)
        conn = _open_conn()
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
            f'<option value="{_esc(d)}"{" selected" if d == effective_date else ""}>{_esc(_short_ru_date(d, year=True))}</option>'
            for d in dates
        ) or '<option value="">Нет дат</option>'

        topbar_right = f"""
        <form id="top-form" method="get" action="/" role="search" style="display:contents;">
          <label for="search-input" class="visually-hidden">Поиск проектов</label>
          <div class="search-box">
            {_SEARCH_SVG}
            <input id="search-input" name="q" type="search" value="{_esc(q or '', fallback='')}"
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
            f'<span>Все категории</span><span class="nav-count">{_fmt_int(catalog_total)}</span></button></li>'
            + "".join(
                f'<li><button type="button" class="nav-item js-cat" data-cat="{_esc(c)}" '
                f'aria-pressed="{"true" if active_cat == c else "false"}">'
                f'<span>{_esc(_CATEGORY_LABELS.get(c, c))}</span>'
                f'<span class="nav-count">{cat_counts.get(c, 0)}</span></button></li>'
                for c in discovery.CATEGORY_NAMES
            )
        )

        lang_nav_html = (
            '<li><button type="button" class="nav-item js-lang" data-lang="" aria-pressed="true">'
            f'<span>Все языки</span><span class="nav-count">{_fmt_int(catalog_total)}</span></button></li>'
            + "".join(
                f'<li><button type="button" class="nav-item js-lang" data-lang="{_esc(lg)}" aria-pressed="false">'
                f'<span class="nav-left"><span class="lang-dot" style="background:{_LANG_COLORS.get(lg.lower(), "#888")}" aria-hidden="true"></span>{_esc(lg)}</span>'
                f'<span class="nav-count">{cnt}</span></button></li>'
                for lg, cnt in sorted(lang_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            )
        )

        new_block = (
            f'<ul class="registry" id="list-new">'
            + "".join(
                _render_row_html(asdict(i), section_kind="new", target_date=daily.target_date)
                for i in daily.new_finds
            )
            + "</ul>"
            if daily.new_finds
            else '<div class="quiet-empty"><span>Новые находки — за выбранный день нет записей</span><span>0</span></div>'
        )

        growing_block = (
            f'<ul class="registry" id="list-growing">'
            + "".join(
                _render_row_html(asdict(i), section_kind="growing", target_date=daily.target_date)
                for i in daily.growing
            )
            + "</ul>"
            if daily.growing
            else '<div class="quiet-empty"><span>Растущие за 24ч — пока нет данных (нужно ≥ 2 соседних дней UTC)</span><span>0</span></div>'
        )

        total_daily = len(daily.new_finds) + len(daily.growing)
        latest_obs = _esc(_human_utc_datetime(sys_totals.get("latest_observed_at")))

        chevron_svg = (
            '<svg class="nav-chevron" width="12" height="12" viewBox="0 0 24 24" '
            'fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">'
            '<path d="m6 9 6 6 6-6"/></svg>'
        )

        main_html = f"""
        <div class="workspace">
          <button id="filter-toggle" type="button" class="ctrl-btn" aria-expanded="false" aria-controls="filters">Разделы и фильтры {chevron_svg}</button>
          <aside id="filters" class="sidebar" aria-label="Навигация и фильтры">
            <div class="sidebar-section">
              <button type="button" class="nav-group-toggle js-group-toggle" data-group="views" aria-expanded="true" aria-controls="group-views">
                <span>Разделы</span>{chevron_svg}
              </button>
              <ul class="nav-list" id="group-views">
                <li><button type="button" class="nav-item js-view" data-view="overview" aria-pressed="true"><span>Обзор дня</span><span class="nav-count">{total_daily}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="new" aria-pressed="false"><span>Новые находки</span><span class="nav-count">{len(daily.new_finds)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="growing" aria-pressed="false"><span>Растущие</span><span class="nav-count">{len(daily.growing)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="catalog" aria-pressed="false"><span>Весь каталог</span><span class="nav-count">{_fmt_int(catalog_total)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="saved" aria-pressed="false"><span>Закладки</span><span class="nav-count" id="saved-count">0</span></button></li>
                <li><a class="nav-item" href="/monitor"><span>Atlas Monitor</span><span class="nav-count">{sys_totals['runs']}</span></a></li>
              </ul>
            </div>

            <div class="sidebar-section">
              <button type="button" class="nav-group-toggle js-group-toggle" data-group="categories" aria-expanded="true" aria-controls="group-categories">
                <span>Категории</span>{chevron_svg}
              </button>
              <ul class="nav-list" id="group-categories">{cat_nav_html}</ul>
            </div>

            <div class="sidebar-section">
              <button type="button" class="nav-group-toggle js-group-toggle" data-group="languages" aria-expanded="true" aria-controls="group-languages">
                <span>Языки</span>{chevron_svg}
              </button>
              <ul class="nav-list" id="group-languages">{lang_nav_html}</ul>
            </div>
          </aside>

          <main id="main-content" tabindex="-1">
            <div class="content-head">
              <h1>
                <span id="view-title">Обзор дня</span>
                <span class="day-summary">{_esc(_short_ru_date(daily.target_date))} · <span id="visible-summary">{_fmt_int(catalog_total)} в каталоге</span></span>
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
              <div class="section-bar"><h2 id="sec-catalog-title">Весь каталог</h2><span id="cnt-catalog">{_fmt_int(catalog_total)}</span></div>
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
              <a class="ctrl-btn" id="peek-gh-link" href="https://github.com" target="_blank" rel="noopener noreferrer">GitHub {_EXT_SVG}</a>
              <button type="button" class="icon-btn" id="peek-close" aria-label="Закрыть панель">{_CLOSE_SVG}</button>
            </div>
          </div>
          <div class="drawer-body" id="peek-body"></div>
        </aside>

        <script src="/static/catalog.js"></script>
        """
        if public_demo:
            main_html = '<div class="demo-note">Демоверсия · снимок каталога на ' + _esc(dates[0] if dates else None) + '</div>' + main_html
        return _render_shell("Лента", topbar_right, main_html, footer_meta=f"· последний снимок {latest_obs}")

    @app.get("/project/{repo_id}", response_class=HTMLResponse)
    def project_page(repo_id: int) -> str:
        conn = _open_conn()
        try:
            detail = storage.fetch_project_detail(conn, repo_id)
            if detail is None:
                raise HTTPException(status_code=404, detail="Repository not found")
            sha = detail["commit_sha"] if isinstance(detail.get("commit_sha"), str) else None
            sec_label, _excluded = security.version_statuses(conn, [(repo_id, sha)])[repo_id]
        finally:
            conn.close()

        full_name = _esc(detail["full_name"])
        desc = _esc(clean_display_description(detail.get("description"), max_len=None))
        topics = feed._parse_topics(detail.get("topics"))
        topics_text = ", ".join(topics) if topics else "не указаны"
        history_list = detail["history"]
        reports_list = detail["security_reports"]

        history_rows = "".join(
            f"""<tr>
              <td data-label="День UTC">{_esc(_short_ru_date(h['obs_day'], year=True))}</td>
              <td data-label="Звёзды">{_fmt_int(h['stars'])}</td>
              <td data-label="Имя на дату">{_esc(h['observed_full_name'])}</td>
              <td data-label="Обновление кода">{_esc(_human_utc_datetime(h['pushed_at']))}</td>
            </tr>"""
            for h in history_list
        )

        report_rows = "".join(
            f"""<tr>
              <td data-label="Дата UTC">{_esc(r['checked_at'])}</td>
              <td data-label="Тип">{_esc(r['check_kind'])}</td>
              <td data-label="Охват">{_esc(r['scope'])}</td>
              <td data-label="Версия / SHA">{_esc(r['version_ref'])}</td>
              <td data-label="Статус">{_esc(r['status'])}</td>
              <td data-label="Итог">{_esc(r['summary'])}</td>
            </tr>"""
            for r in reports_list
        ) or '<tr><td colspan="6">Отчётов безопасности пока нет.</td></tr>'

        topbar_right = f'<a class="ctrl-btn" href="/">← К ленте</a><a class="ctrl-btn" href="{_esc(detail["html_url"])}" target="_blank" rel="noopener noreferrer">GitHub {_EXT_SVG}</a>'

        main_html = f"""
        <main id="main-content" tabindex="-1" style="max-width:1120px;width:100%;margin-inline:auto;padding:1.5rem 1.25rem;flex:1;">
          <div class="content-head" style="margin-bottom:0.4rem;">
            <h1 class="project-title">{full_name}</h1>
            <button type="button" class="ctrl-btn js-save-btn" data-repo-id="{repo_id}" aria-pressed="false">
              {_BOOKMARK_SVG}<span class="js-save-text">В закладки</span>
            </button>
          </div>
          <p style="margin:0 0 1.25rem;color:var(--ink-secondary);font-size:0.92rem;max-width:74ch;">{desc}</p>

          <div class="meta-grid meta-grid-4 project-meta">
            <div class="meta-cell"><div class="meta-label">Звёзды</div><div class="meta-val">{_fmt_int(detail['stars'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Язык</div><div class="meta-val">{_esc(detail.get('language'))}</div></div>
            <div class="meta-cell"><div class="meta-label">Категория</div><div class="meta-val">{_esc(_CATEGORY_LABELS.get(detail.get('category'), detail.get('category')))}</div></div>
            <div class="meta-cell"><div class="meta-label">Лицензия</div><div class="meta-val">{_esc(detail.get('license_spdx'))}</div></div>
            <div class="meta-cell"><div class="meta-label">Создан на GitHub</div><div class="meta-val">{_esc(_short_ru_date(detail.get('created_at'), year=True))}</div></div>
            <div class="meta-cell"><div class="meta-label">Впервые в Atlas</div><div class="meta-val">{_esc(_short_ru_date(detail.get('first_seen_day'), year=True))}</div></div>
            <div class="meta-cell"><div class="meta-label">Теги</div><div class="meta-val">{_esc(topics_text)}</div></div>
            <div class="meta-cell"><div class="meta-label">Статус проверки</div><div class="meta-val">{_esc(sec_label)}</div></div>
          </div>

          <div class="section-bar"><h2>История наблюдений</h2><span>{len(history_list)} дн.</span></div>
          {_render_sparkline(history_list)}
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
        return _render_shell(str(detail["full_name"]), topbar_right, main_html)

    @app.get("/monitor", response_class=HTMLResponse)
    @app.get("/status", response_class=HTMLResponse)
    def status_page() -> str:
        st = api_status()
        totals = st["totals"]
        monitor_html = _render_monitor(st)
        runs_rows = "".join(
            f"""<tr>
              <td data-label="Время UTC">{_esc(r['observed_at'])}</td>
              <td data-label="Запрос / режим">{_esc(r['query'])}</td>
              <td data-label="Принято">{_esc(r['accepted'])}</td>
              <td data-label="Отклонено">{_esc(r['rejected'])}</td>
              <td data-label="Run ID">{_esc(str(r['run_id'])[:12])}</td>
            </tr>"""
            for r in st["recent_runs"]
        ) or '<tr><td colspan="5">Запусков пока нет.</td></tr>'

        ing_rows = "".join(
            f"""<tr>
              <td data-label="Время UTC">{_esc(e['observed_at'])}</td>
              <td data-label="Repo ID">{_esc(e['repo_id'])}</td>
              <td data-label="Запрос">{'да' if e['attempted'] else 'пропущен'}</td>
              <td data-label="HTTP">{_esc(e['http_status'])}</td>
              <td data-label="Причина">{_esc(e['reason'])}</td>
            </tr>"""
            for e in st["recent_ingestion_errors"]
        ) or '<tr><td colspan="5">Ошибок загрузки Voyager не зафиксировано.</td></tr>'

        val_rows = "".join(
            f"""<tr>
              <td data-label="Время UTC">{_esc(v['observed_at'])}</td>
              <td data-label="Индекс">#{_esc(v['record_index'])}</td>
              <td data-label="Поле">{_esc(v['field_name'])}</td>
              <td data-label="Причина">{_esc(v['reason'])}</td>
            </tr>"""
            for v in st["recent_validation_errors"]
        ) or '<tr><td colspan="4">Ошибок валидации Compass не зафиксировано.</td></tr>'

        topbar_right = '<a class="ctrl-btn" href="/">← К ленте</a>'
        main_html = f"""
        <main id="main-content" tabindex="-1" style="max-width:1240px;width:100%;margin-inline:auto;padding:1.5rem 1.25rem;flex:1;">
          <div class="content-head">
            <h1>Atlas Monitor <span class="day-summary">{st['day']} · UTC</span></h1>
            <a class="ctrl-btn" href="/monitor">Обновить</a>
          </div>
          {monitor_html}
          <div class="section-bar"><h2>Статус базы SQLite</h2></div>
          <div class="meta-grid meta-grid-4">
            <div class="meta-cell"><div class="meta-label">Публичных проектов</div><div class="meta-val">{_fmt_int(totals['public_repositories'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Снимков звёзд</div><div class="meta-val">{_fmt_int(totals['snapshots'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Пакетов</div><div class="meta-val">{_fmt_int(totals['runs'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Отчётов проверок</div><div class="meta-val">{_fmt_int(totals['security_reports'])}</div></div>
          </div>

          <div class="section-bar"><h2>Последние пакеты</h2><span>{len(st['recent_runs'])}</span></div>
          <div tabindex="0" role="region" aria-labelledby="runs-cap" class="table-wrapper">
            <table class="data-table">
              <caption id="runs-cap">Загрузка и валидация · UTC</caption>
              <thead>
                <tr>
                  <th scope="col">Время UTC</th>
                  <th scope="col">Запрос / режим</th>
                  <th scope="col">Принято</th>
                  <th scope="col">Отклонено</th>
                  <th scope="col">Run ID</th>
                </tr>
              </thead>
              <tbody>{runs_rows}</tbody>
            </table>
          </div>

          <div class="section-bar"><h2>Ошибки загрузки Voyager</h2><span>{len(st['recent_ingestion_errors'])}</span></div>
          <div tabindex="0" role="region" aria-labelledby="ing-cap" class="table-wrapper">
            <table class="data-table">
              <caption id="ing-cap">Журнал частичных сбоев ingestion_errors</caption>
              <thead>
                <tr>
                  <th scope="col">Время UTC</th>
                  <th scope="col">Repo ID</th>
                  <th scope="col">Запрос</th>
                  <th scope="col">HTTP</th>
                  <th scope="col">Причина</th>
                </tr>
              </thead>
              <tbody>{ing_rows}</tbody>
            </table>
          </div>

          <div class="section-bar"><h2>Отказы контракта Compass</h2><span>{len(st['recent_validation_errors'])}</span></div>
          <div tabindex="0" role="region" aria-labelledby="val-cap" class="table-wrapper">
            <table class="data-table">
              <caption id="val-cap">Журнал отклонённых записей validation_errors</caption>
              <thead>
                <tr>
                  <th scope="col">Время UTC</th>
                  <th scope="col">Индекс</th>
                  <th scope="col">Поле</th>
                  <th scope="col">Причина</th>
                </tr>
              </thead>
              <tbody>{val_rows}</tbody>
            </table>
          </div>
        </main>
        """
        return _render_shell("Atlas Monitor", topbar_right, main_html)

    return app
