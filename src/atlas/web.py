"""FastAPI web application for Atlas Stage 6 (25-point Linear/Vercel design brief)."""

from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse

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

_REPO_SVG = (
    '<svg class="repo-icon" width="14" height="14" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">'
    '<path d="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8ZM5 12.25a.25.25 0 0 1 .25-.25h3.5a.25.25 0 0 1 .25.25v3.25a.25.25 0 0 1-.4.2l-1.45-1.087a.249.249 0 0 0-.3 0L5.4 15.7a.25.25 0 0 1-.4-.2Z"/>'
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


def _short_ru_date(iso_day: str | None) -> str:
    if not iso_day or len(iso_day) < 10:
        return "—"
    try:
        dt = datetime.strptime(iso_day[:10], "%Y-%m-%d")
        return f"{dt.day} {_MONTHS_RU[dt.month]}"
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


_CSS = """
:root {
  --bg: #f7f6f2;
  --surface: #ffffff;
  --surface-hover: #f1f0ea;
  --surface-subtle: #eceae3;
  --ink: #141413;
  --ink-secondary: #52514c;
  --muted: #7b7972;
  --border: #e4e2da;
  --border-strong: #ccc9be;
  --accent: #b86528;
  --accent-soft: rgba(184, 101, 40, 0.11);
  --accent-border: rgba(184, 101, 40, 0.30);
  --ok: #1f7a4c;
  --panel-shadow: 0 1px 3px rgba(20, 20, 19, 0.04);
  --drawer-shadow: -12px 0 36px rgba(20, 20, 19, 0.12);
  --mono: "JetBrains Mono", "Cascadia Code", "Consolas", ui-monospace, monospace;
  --sans: "Inter", "Segoe UI", system-ui, -apple-system, sans-serif;
  --radius: 8px;
  --radius-sm: 6px;
  --ease-out: cubic-bezier(0.22, 1, 0.36, 1);
}

html[data-theme="dark"] {
  --bg: #0d1117;
  --surface: #161b22;
  --surface-hover: #1c2128;
  --surface-subtle: #21262d;
  --ink: #f0f6fc;
  --ink-secondary: #b3bac4;
  --muted: #7d8590;
  --border: #30363d;
  --border-strong: #484f58;
  --accent: #d4803d;
  --accent-soft: rgba(212, 128, 61, 0.14);
  --accent-border: rgba(212, 128, 61, 0.36);
  --ok: #3fb950;
  --panel-shadow: 0 1px 3px rgba(1, 4, 9, 0.38);
  --drawer-shadow: -16px 0 40px rgba(1, 4, 9, 0.65);
}

/* Curated rainbow accent presets */
html[data-accent="red"] { --accent: #c93c37; --accent-soft: rgba(201, 60, 55, 0.11); --accent-border: rgba(201, 60, 55, 0.32); }
html[data-theme="dark"][data-accent="red"] { --accent: #f47067; --accent-soft: rgba(244, 112, 103, 0.14); --accent-border: rgba(244, 112, 103, 0.36); }

html[data-accent="yellow"] { --accent: #9a6700; --accent-soft: rgba(154, 103, 0, 0.11); --accent-border: rgba(154, 103, 0, 0.32); }
html[data-theme="dark"][data-accent="yellow"] { --accent: #d29922; --accent-soft: rgba(210, 153, 34, 0.15); --accent-border: rgba(210, 153, 34, 0.38); }

html[data-accent="green"] { --accent: #1a7f37; --accent-soft: rgba(26, 127, 55, 0.11); --accent-border: rgba(26, 127, 55, 0.32); }
html[data-theme="dark"][data-accent="green"] { --accent: #3fb950; --accent-soft: rgba(63, 185, 80, 0.14); --accent-border: rgba(63, 185, 80, 0.36); }

html[data-accent="cyan"] { --accent: #0b7a8a; --accent-soft: rgba(11, 122, 138, 0.11); --accent-border: rgba(11, 122, 138, 0.32); }
html[data-theme="dark"][data-accent="cyan"] { --accent: #39c5cf; --accent-soft: rgba(57, 197, 207, 0.14); --accent-border: rgba(57, 197, 207, 0.36); }

html[data-accent="blue"] { --accent: #0969da; --accent-soft: rgba(9, 105, 218, 0.11); --accent-border: rgba(9, 105, 218, 0.32); }
html[data-theme="dark"][data-accent="blue"] { --accent: #58a6ff; --accent-soft: rgba(88, 166, 255, 0.14); --accent-border: rgba(88, 166, 255, 0.36); }

html[data-accent="violet"] { --accent: #8250df; --accent-soft: rgba(130, 80, 223, 0.11); --accent-border: rgba(130, 80, 223, 0.32); }
html[data-theme="dark"][data-accent="violet"] { --accent: #a371f7; --accent-soft: rgba(163, 113, 247, 0.15); --accent-border: rgba(163, 113, 247, 0.38); }

.accent-wrap {
  position: relative;
}

.accent-dot-btn {
  width: 32px;
  height: 32px;
  padding: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.accent-dot-btn:hover {
  border-color: var(--border-strong);
}

.accent-swatch-dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  background: var(--accent);
}

.accent-popover {
  position: absolute;
  top: calc(100% + 6px);
  right: 0;
  z-index: 80;
  display: flex;
  align-items: center;
  gap: 0.35rem;
  padding: 0.4rem 0.5rem;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--panel-shadow);
}

.swatch-opt {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  border: 2px solid transparent;
  cursor: pointer;
  padding: 0;
  transition: transform 0.14s var(--ease-out);
}

.swatch-opt:hover {
  transform: scale(1.14);
}

.swatch-opt[aria-pressed="true"] {
  border-color: var(--ink);
}

*, *::before, *::after { box-sizing: border-box; }
[hidden] { display: none !important; }

html {
  background: var(--bg);
  color: var(--ink);
  font-family: var(--sans);
  font-size: 16.5px;
  line-height: 1.48;
  scrollbar-gutter: stable;
  -webkit-font-smoothing: antialiased;
  -webkit-text-size-adjust: 100%;
}

body {
  margin: 0;
  padding-top: 50px;
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

.visually-hidden:where(:not(:focus-within, :active)) {
  position: absolute !important;
  clip-path: inset(50%) !important;
  overflow: hidden !important;
  width: 1px !important;
  height: 1px !important;
  margin: -1px !important;
  padding: 0 !important;
  border: 0 !important;
  white-space: nowrap !important;
}

.skip-link:focus-visible {
  position: fixed;
  top: 0.6rem;
  left: 0.6rem;
  z-index: 200;
  background: var(--ink);
  color: var(--bg);
  padding: 0.4rem 0.75rem;
  border-radius: var(--radius-sm);
  text-decoration: none;
  font-family: var(--mono);
  font-size: 0.78rem;
}

:where(a, button, input, select, [tabindex="0"]):focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

/* Compact 50px Top Bar (Q10) */
header.topbar {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 30;
  height: 50px;
  background: var(--bg);
  border-bottom: 1px solid var(--border);
}

.topbar-inner {
  max-width: 1320px;
  height: 100%;
  margin-inline: auto;
  padding-inline: 1.25rem;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
}

.brand {
  color: var(--ink);
  text-decoration: none;
  font-weight: 600;
  font-size: 0.98rem;
  letter-spacing: -0.015em;
  flex-shrink: 0;
}

.topbar-controls {
  display: flex;
  align-items: center;
  gap: 0.45rem;
  flex: 1;
  justify-content: flex-end;
}

.search-box {
  position: relative;
  display: flex;
  align-items: center;
  width: min(310px, 100%);
}

.search-box svg {
  position: absolute;
  left: 0.65rem;
  color: var(--muted);
  pointer-events: none;
}

.search-box input {
  width: 100%;
  height: 32px;
  padding: 0 2rem 0 2rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--ink);
  font-family: var(--sans);
  font-size: 0.84rem;
}

.search-box input:hover {
  border-color: var(--border-strong);
}

.kbd-hint {
  position: absolute;
  right: 0.45rem;
  padding: 0.05rem 0.35rem;
  border: 1px solid var(--border);
  border-radius: 4px;
  background: var(--bg);
  color: var(--muted);
  font-family: var(--mono);
  font-size: 0.68rem;
  pointer-events: none;
}

.ctrl-select,
.ctrl-btn {
  height: 32px;
  padding: 0 0.6rem;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  color: var(--ink-secondary);
  font-family: var(--mono);
  font-size: 0.75rem;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 0.35rem;
  text-decoration: none;
}

.ctrl-select:hover,
.ctrl-btn:hover {
  border-color: var(--border-strong);
  color: var(--ink);
}

#theme-toggle {
  min-width: 98px;
  justify-content: center;
}

/* 2-Column Linear Frame (Q9) */
.workspace {
  flex: 1;
  width: 100%;
  max-width: 1320px;
  margin-inline: auto;
  padding: 1.25rem;
  display: grid;
  grid-template-columns: 216px minmax(0, 1fr);
  gap: 1.5rem;
  align-items: start;
}

aside.sidebar {
  display: flex;
  flex-direction: column;
  gap: 1.15rem;
}

.nav-group-toggle {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0.2rem 0.55rem;
  margin-bottom: 0.2rem;
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  font-family: var(--mono);
  font-size: 0.68rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--muted);
  cursor: pointer;
  transition: color 0.16s var(--ease-out), background 0.16s var(--ease-out);
}

.nav-group-toggle:hover {
  color: var(--ink);
  background: var(--surface-hover);
}

.nav-chevron {
  transition: transform 0.22s var(--ease-out);
}

.nav-group-toggle[aria-expanded="false"] .nav-chevron {
  transform: rotate(-90deg);
}

.nav-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}

.nav-item {
  width: 100%;
  min-height: 31px;
  padding: 0.25rem 0.55rem;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--ink-secondary);
  font-family: var(--sans);
  font-size: 0.85rem;
  font-weight: 500;
  text-align: left;
  text-decoration: none;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.nav-item:hover {
  background: var(--surface-hover);
  color: var(--ink);
}

.nav-item[aria-pressed="true"],
.nav-item[aria-current="page"] {
  background: var(--surface);
  color: var(--ink);
  border-color: var(--border);
  box-shadow: var(--panel-shadow);
}

.nav-item[aria-pressed="true"] .nav-label-dot {
  background: var(--accent);
}

.nav-left {
  display: inline-flex;
  align-items: center;
  gap: 0.45rem;
  min-width: 0;
}

.nav-count {
  font-family: var(--mono);
  font-size: 0.71rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.lang-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

/* Main Content Area (Q11: no marketing hero) */
.content-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  min-height: 32px;
  margin-bottom: 0.85rem;
}

.content-head h1 {
  margin: 0;
  font-size: 1.05rem;
  font-weight: 600;
  letter-spacing: -0.015em;
  display: inline-flex;
  align-items: baseline;
  gap: 0.6rem;
}

.day-summary {
  font-family: var(--mono);
  font-size: 0.75rem;
  font-weight: 400;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}

/* Sections & Registry Rows (Q13-Q18, Q23) */
.section-block {
  margin-bottom: 1.35rem;
}

.section-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 0.2rem 0.4rem;
}

.section-bar h2 {
  margin: 0;
  font-family: var(--mono);
  font-size: 0.72rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.08em;
  color: var(--muted);
}

.section-bar span {
  font-family: var(--mono);
  font-size: 0.72rem;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

.quiet-empty {
  padding: 0.6rem 0.85rem;
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--surface);
  color: var(--muted);
  font-size: 0.82rem;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.registry {
  list-style: none;
  margin: 0;
  padding: 0;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--panel-shadow);
  overflow: hidden;
}

/* Compact 2-line ~68px row */
@keyframes rowReveal {
  from {
    opacity: 0;
    transform: translateY(7px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}

.feed-row {
  position: relative;
  padding: 0.95rem 1.15rem;
  border-bottom: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 0.45rem;
  cursor: pointer;
  transition: background 0.18s var(--ease-out);
  animation: rowReveal 0.34s var(--ease-out) both;
}

.feed-row .row-line1,
.feed-row .row-line2 {
  transition: transform 0.22s var(--ease-out);
}

.feed-row:nth-child(1) { animation-delay: 15ms; }
.feed-row:nth-child(2) { animation-delay: 35ms; }
.feed-row:nth-child(3) { animation-delay: 55ms; }
.feed-row:nth-child(4) { animation-delay: 75ms; }
.feed-row:nth-child(5) { animation-delay: 95ms; }
.feed-row:nth-child(n+6) { animation-delay: 110ms; }

.feed-row::before {
  content: "";
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 2px;
  background: var(--accent);
  transform: scaleY(0);
  transform-origin: center;
  transition: transform 0.22s var(--ease-out);
}

.feed-row:last-child {
  border-bottom: none;
}

.feed-row:hover {
  background: var(--surface-hover);
}

.feed-row:hover .row-line1,
.feed-row:hover .row-line2 {
  transform: translateX(4px);
}

.feed-row:hover::before {
  transform: scaleY(1);
}

.ctrl-btn,
.nav-item,
.icon-btn {
  transition: background 0.18s var(--ease-out), border-color 0.18s var(--ease-out), color 0.18s var(--ease-out);
}

.icon-btn:active {
  transform: scale(0.95);
}

.row-line1 {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem;
  min-height: 24px;
}

.row-meta-left {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.5rem 0.65rem;
  min-width: 0;
}

.repo-title {
  margin: 0;
  font-size: 0.98rem;
  font-weight: 600;
  letter-spacing: -0.015em;
  white-space: nowrap;
}

.repo-title a {
  color: var(--ink);
  text-decoration: none;
}

.repo-owner {
  color: var(--muted);
  font-weight: 400;
}

.repo-title a:hover .repo-name {
  color: var(--accent);
}

.reason-badge {
  font-family: var(--mono);
  font-size: 0.69rem;
  padding: 0.06rem 0.42rem;
  border-radius: 4px;
  border: 1px solid var(--accent-border);
  background: var(--accent-soft);
  color: var(--accent);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.cat-tag {
  font-family: var(--mono);
  font-size: 0.69rem;
  padding: 0.06rem 0.42rem;
  border-radius: 4px;
  background: var(--surface-subtle);
  color: var(--ink-secondary);
  white-space: nowrap;
}

.lang-tag {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-family: var(--mono);
  font-size: 0.71rem;
  color: var(--ink-secondary);
  white-space: nowrap;
}

.sec-tag {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  font-family: var(--mono);
  font-size: 0.7rem;
  color: var(--muted);
  white-space: nowrap;
}

.sec-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--border-strong);
}

.sec-tag.is-ok { color: var(--ok); }
.sec-tag.is-ok .sec-dot { background: var(--ok); }
.sec-tag.is-warn { color: var(--accent); }
.sec-tag.is-warn .sec-dot { background: var(--accent); }

.row-meta-right {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  flex-shrink: 0;
}

.repo-icon {
  color: var(--muted);
  flex-shrink: 0;
  margin-right: 0.15rem;
}

.stars-num {
  display: inline-flex;
  align-items: center;
  gap: 0.3rem;
  height: 26px;
  padding: 0 0.55rem;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg);
  font-family: var(--mono);
  font-size: 0.76rem;
  font-weight: 600;
  color: var(--ink);
  font-variant-numeric: tabular-nums;
  margin-right: 0.15rem;
}

.stars-num svg {
  color: var(--muted);
}

.icon-btn {
  width: 26px;
  height: 26px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: 5px;
  background: transparent;
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  text-decoration: none;
}

.icon-btn:hover {
  border-color: var(--border);
  background: var(--bg);
  color: var(--ink);
}

.icon-btn.is-save[aria-pressed="true"] {
  color: var(--accent);
  border-color: var(--accent-border);
  background: var(--accent-soft);
}

.icon-btn.is-save[aria-pressed="true"] svg {
  fill: var(--accent);
  stroke: var(--accent);
}

.row-line2 {
  margin: 0;
  color: var(--ink-secondary);
  font-size: 0.84rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* Side Peek Drawer (Q21) with smooth slide/fade motion */
.drawer-backdrop {
  position: fixed;
  inset: 0;
  z-index: 50;
  background: rgba(0, 0, 0, 0.42);
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.26s var(--ease-out);
}

.drawer-backdrop.is-open {
  opacity: 1;
  pointer-events: auto;
}

aside.peek-drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  z-index: 60;
  width: min(540px, 100vw);
  background: var(--surface);
  border-left: 1px solid var(--border);
  box-shadow: var(--drawer-shadow);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  transform: translateX(100%);
  visibility: hidden;
  will-change: transform;
  transition: transform 0.32s var(--ease-out), visibility 0.32s var(--ease-out);
}

aside.peek-drawer.is-open {
  transform: translateX(0);
  visibility: visible;
}

/* Telegram-style circular View Transition for theme switch */
::view-transition-old(root),
::view-transition-new(root) {
  animation: none;
  mix-blend-mode: normal;
}
::view-transition-old(root) { z-index: 1; }
::view-transition-new(root) { z-index: 9999; }

@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation-duration: 0.01ms !important;
    transition-duration: 0.01ms !important;
  }
}

.drawer-top {
  height: 50px;
  padding-inline: 1.15rem;
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem;
}

.drawer-top-actions {
  display: flex;
  align-items: center;
  gap: 0.4rem;
}

.drawer-body {
  flex: 1;
  overflow-y: auto;
  padding: 1.25rem;
}

.drawer-title {
  margin: 0 0 0.45rem;
  font-size: 1.28rem;
  font-weight: 600;
  letter-spacing: -0.025em;
  line-height: 1.25;
}

.drawer-badges {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.45rem 0.65rem;
  margin-bottom: 0.9rem;
}

.drawer-desc-wrap {
  margin: 0 0 1.35rem;
  padding-bottom: 1.15rem;
  border-bottom: 1px solid var(--border);
}

.drawer-lead {
  margin: 0 0 0.45rem;
  color: var(--ink);
  font-size: 0.96rem;
  font-weight: 500;
  line-height: 1.5;
}

.drawer-desc {
  margin: 0 0 0.9rem;
  color: var(--ink-secondary);
  font-size: 0.87rem;
  line-height: 1.6;
}

.topic-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
  margin: 0 0 1.35rem;
}

.topic-pill {
  font-family: var(--mono);
  font-size: 0.7rem;
  padding: 0.14rem 0.5rem;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--ink-secondary);
}

.prop-list {
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg);
  margin-bottom: 1.35rem;
  overflow: hidden;
}

.prop-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.55rem 0.85rem;
  border-bottom: 1px solid var(--border);
  font-size: 0.82rem;
}

.prop-row:last-child {
  border-bottom: none;
}

.prop-key {
  color: var(--muted);
  font-size: 0.78rem;
  flex-shrink: 0;
}

.prop-val {
  font-family: var(--mono);
  font-size: 0.78rem;
  color: var(--ink);
  text-align: right;
  font-variant-numeric: tabular-nums;
}

/* Detail & Status Tables/Grids */
.meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg);
  overflow: hidden;
  margin-bottom: 1.25rem;
}

.meta-grid-4 {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.meta-cell {
  padding: 0.65rem 0.85rem;
  border-right: 1px solid var(--border);
  border-bottom: 1px solid var(--border);
}

.meta-grid:not(.meta-grid-4) .meta-cell:nth-child(2n),
.meta-grid-4 .meta-cell:nth-child(4n) {
  border-right: none;
}

.meta-label {
  font-family: var(--mono);
  font-size: 0.66rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
}

.meta-val {
  margin-top: 0.18rem;
  font-family: var(--mono);
  font-size: 0.82rem;
  font-weight: 600;
  color: var(--ink);
  font-variant-numeric: tabular-nums;
  word-break: break-word;
}

.chart-panel {
  border: 1px solid var(--border);
  border-radius: var(--radius);
  background: var(--bg);
  padding: 0.85rem 1rem;
  margin-bottom: 1rem;
}

.table-wrapper {
  overflow: auto;
  max-inline-size: 100%;
  container-type: inline-size;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  margin-bottom: 1.35rem;
}

table.data-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  font-size: 0.81rem;
}

table.data-table caption {
  text-align: left;
  padding: 0.55rem 0.85rem;
  font-family: var(--mono);
  font-size: 0.7rem;
  color: var(--muted);
  border-bottom: 1px solid var(--border);
}

table.data-table th,
table.data-table td {
  text-align: left;
  padding: 0.5rem 0.85rem;
  border-bottom: 1px solid var(--border);
  font-variant-numeric: tabular-nums;
}

table.data-table tbody tr:last-child td {
  border-bottom: none;
}

table.data-table thead th {
  font-family: var(--mono);
  font-size: 0.68rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
}

/* Quiet Footer (Q25) */
footer.site-footer {
  border-top: 1px solid var(--border);
  padding: 0.75rem 1.25rem;
  font-family: var(--mono);
  font-size: 0.71rem;
  color: var(--muted);
}

.footer-inner {
  max-width: 1320px;
  margin-inline: auto;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 0.5rem 1rem;
}

.footer-inner a {
  color: var(--ink-secondary);
  text-decoration: none;
}

.footer-inner a:hover {
  color: var(--ink);
}

@container (width < 380px) {
  table.data-table,
  table.data-table thead,
  table.data-table tbody,
  table.data-table tr,
  table.data-table th,
  table.data-table td { display: block; }
  table.data-table thead { display: none; }
  table.data-table tr { border-bottom: 1px solid var(--border); padding: 0.35rem 0; }
  table.data-table td { border-bottom: none; padding: 0.2rem 0.85rem; }
  table.data-table td[data-label]::before {
    content: attr(data-label) ": ";
    font-family: var(--mono);
    font-size: 0.69rem;
    color: var(--muted);
  }
}

@media (max-width: 860px) {
  .workspace {
    grid-template-columns: 1fr;
    gap: 1rem;
    padding: 0.9rem;
  }
  aside.sidebar {
    position: static;
    flex-direction: row;
    flex-wrap: wrap;
    gap: 0.5rem;
  }
  .sidebar-section {
    flex: 1 1 100%;
  }
  .nav-list {
    flex-direction: row;
    flex-wrap: wrap;
    gap: 0.3rem;
  }
  .nav-item {
    width: auto;
  }
  .meta-grid-4 {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .row-line2 {
    white-space: normal;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
  }
}
"""

_THEME_INIT_SCRIPT = """
<script>
(() => {
  try {
    const saved = localStorage.getItem("atlas_theme_v1");
    const theme = saved || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    document.documentElement.dataset.theme = theme;
    const accent = localStorage.getItem("atlas_accent_v1");
    if (accent) document.documentElement.dataset.accent = accent;
  } catch {}
})();
</script>
"""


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
  {_THEME_INIT_SCRIPT}
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap" rel="stylesheet">
  <style>{_CSS}</style>
</head>
<body>
  <a href="#main-content" class="skip-link visually-hidden">Перейти к содержимому</a>
  <header class="topbar">
    <div class="topbar-inner">
      <div style="display:flex;align-items:center;gap:0.65rem;flex-shrink:0;">
        <a class="brand" href="/">Atlas</a>
        <button type="button" class="ctrl-btn" id="auto-translate-toggle" aria-pressed="false" title="Автоперевод описаний на русский">RU: Выкл</button>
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
      <span><a href="/status">Статус базы</a> · <a href="/api/feed">JSON API</a> · <a href="/docs">OpenAPI</a></span>
    </div>
  </footer>
  <script>
  (() => {{
    const btn = document.getElementById("theme-toggle");
    const label = document.getElementById("theme-label");
    if (!btn) return;
    const sync = () => {{
      const dark = document.documentElement.dataset.theme === "dark";
      label.textContent = dark ? "Тёмная" : "Светлая";
    }};
    const applyTheme = (next) => {{
      document.documentElement.dataset.theme = next;
      try {{ localStorage.setItem("atlas_theme_v1", next); }} catch {{}}
      sync();
    }};
    sync();
    btn.addEventListener("click", (ev) => {{
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      if (!document.startViewTransition || reduced) {{
        applyTheme(next);
        return;
      }}
      const rect = btn.getBoundingClientRect();
      const x = ev.clientX || (rect.left + rect.width / 2);
      const y = ev.clientY || (rect.top + rect.height / 2);
      const endRadius = Math.hypot(
        Math.max(x, window.innerWidth - x),
        Math.max(y, window.innerHeight - y)
      );
      const transition = document.startViewTransition(() => applyTheme(next));
      transition.ready.then(() => {{
        document.documentElement.animate(
          {{
            clipPath: [
              `circle(0px at ${{x}}px ${{y}}px)`,
              `circle(${{endRadius}}px at ${{x}}px ${{y}}px)`,
            ],
          }},
          {{
            duration: 820,
            easing: "cubic-bezier(0.25, 1, 0.5, 1)",
            pseudoElement: "::view-transition-new(root)",
          }}
        );
      }});
    }});

    // Accent color picker
    const accBtn = document.getElementById("accent-btn");
    const accPop = document.getElementById("accent-popover");
    if (accBtn && accPop) {{
      const syncAccent = () => {{
        const cur = document.documentElement.dataset.accent || "amber";
        accPop.querySelectorAll(".swatch-opt").forEach((s) => {{
          s.setAttribute("aria-pressed", s.dataset.accent === cur ? "true" : "false");
        }});
      }};
      syncAccent();
      accBtn.addEventListener("click", (ev) => {{
        ev.stopPropagation();
        const open = accPop.hidden;
        accPop.hidden = !open;
        accBtn.setAttribute("aria-expanded", open ? "true" : "false");
      }});
      accPop.querySelectorAll(".swatch-opt").forEach((s) => {{
        s.addEventListener("click", (ev) => {{
          ev.stopPropagation();
          const val = s.dataset.accent;
          if (val === "amber") delete document.documentElement.dataset.accent;
          else document.documentElement.dataset.accent = val;
          try {{ localStorage.setItem("atlas_accent_v1", val); }} catch {{}}
          syncAccent();
          accPop.hidden = true;
          accBtn.setAttribute("aria-expanded", "false");
        }});
      }});
      document.addEventListener("click", () => {{
        if (!accPop.hidden) {{
          accPop.hidden = true;
          accBtn.setAttribute("aria-expanded", "false");
        }}
      }});
    }}
  }})();
  </script>
</body>
</html>"""


def _render_sparkline(history: list[dict[str, Any]]) -> str:
    if len(history) < 2:
        return (
            '<div class="quiet-empty" style="margin-bottom:1rem;">'
            "<span>График роста появится после накопления минимум 2 календарных дней UTC.</span>"
            f"<span>Снимков: {len(history)}</span></div>"
        )
    values = [int(h["stars"]) for h in history]
    min_v, max_v = min(values), max(values)
    span = max(1, max_v - min_v)
    width, height, pad_l, pad_r, pad_y = 640, 148, 56, 18, 22
    plot_w = width - pad_l - pad_r
    plot_h = height - 2 * pad_y
    step_x = plot_w / max(1, len(values) - 1)
    coords: list[tuple[float, float]] = []
    for idx, val in enumerate(values):
        x = pad_l + idx * step_x
        y = height - pad_y - ((val - min_v) / span) * plot_h
        coords.append((x, y))
    polyline = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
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
        <text x="{pad_l - 8}" y="{pad_y + 4}" text-anchor="end" fill="var(--muted)" font-size="10" font-family="monospace">{_fmt_int(max_v)}</text>
        <text x="{pad_l - 8}" y="{height - pad_y + 4}" text-anchor="end" fill="var(--muted)" font-size="10" font-family="monospace">{_fmt_int(min_v)}</text>
        <text x="{pad_l}" y="{height - 4}" text-anchor="start" fill="var(--muted)" font-size="10" font-family="monospace">{first_day}</text>
        <text x="{width - pad_r}" y="{height - 4}" text-anchor="end" fill="var(--muted)" font-size="10" font-family="monospace">{last_day}</text>
        <polyline fill="none" stroke="var(--accent)" stroke-width="2" points="{polyline}" />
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
        reason_badge = f'<span class="reason-badge">Новый · {_esc(_short_ru_date(target_date))}</span>'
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
          {_REPO_SVG}
          <h3 class="repo-title"><a class="js-repo-link" href="/project/{repo_id}">{title_inner}</a></h3>
          {reason_badge}
          {cat_html}
          {lang_html}
          <span class="{sec_cls}"><span class="sec-dot" aria-hidden="true"></span>{_esc(sec_short)}</span>
        </div>
        <div class="row-meta-right">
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


def create_app(
    db_path: Path | str = DEFAULT_DB_PATH,
    *,
    translator: Callable[[str], str] | None = None,
) -> FastAPI:
    """Create a read-only FastAPI application backed by Atlas SQLite storage."""
    app = FastAPI(title="Atlas", version="0.6.0")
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

    @app.get("/api/status")
    def api_status() -> dict[str, Any]:
        conn = _open_conn()
        try:
            return storage.fetch_system_status(conn)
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

    @app.get("/api/projects")
    def api_projects(
        q: str | None = Query(default=None),
        category: str | None = Query(default=None),
        language: str | None = Query(default=None),
    ) -> dict[str, Any]:
        conn = _open_conn()
        try:
            rows = storage.fetch_catalog(conn, query=q, category=category, language=language)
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
            catalog_rows = storage.fetch_catalog(conn, query=q, category=category)
            cat_statuses = security.assessments(
                conn,
                [(int(r["repo_id"]), r["commit_sha"] if isinstance(r["commit_sha"], str) else None) for r in catalog_rows],
            )
            catalog = []
            lang_counts: dict[str, int] = {}
            cat_counts: dict[str, int] = {}
            for r in catalog_rows:
                assessment = cat_statuses[int(r["repo_id"])]
                if assessment.excluded:
                    continue
                item = dict(r)
                item["security_status"] = assessment.label
                item["security_level"] = assessment.level
                if item.get("language"):
                    lg = str(item["language"])
                    lang_counts[lg] = lang_counts.get(lg, 0) + 1
                if item.get("category"):
                    ct = str(item["category"])
                    cat_counts[ct] = cat_counts.get(ct, 0) + 1
                catalog.append(item)
            sys_totals = storage.fetch_system_status(conn)["totals"]
        finally:
            conn.close()

        date_options = "".join(
            f'<option value="{_esc(d)}"{" selected" if d == effective_date else ""}>{_esc(d)}</option>'
            for d in dates
        ) or '<option value="">Нет дат</option>'

        topbar_right = f"""
        <form id="top-form" method="get" action="/" role="search" style="display:contents;">
          <label for="search-input" class="visually-hidden">Поиск проектов</label>
          <div class="search-box">
            {_SEARCH_SVG}
            <input id="search-input" name="q" type="search" value="{_esc(q or '', fallback='')}"
                   placeholder="Поиск проектов...">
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
            f'<span>Все категории</span><span class="nav-count">{len(catalog)}</span></button></li>'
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
            f'<span>Все языки</span><span class="nav-count">{len(catalog)}</span></button></li>'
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

        catalog_block = (
            f'<ul class="registry" id="list-catalog">'
            + "".join(_render_row_html(item, section_kind="catalog") for item in catalog)
            + "</ul>"
            if catalog
            else '<div class="quiet-empty"><span>База пуста — запустите python -m atlas --discover</span><span>0</span></div>'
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
          <aside class="sidebar" aria-label="Навигация и фильтры">
            <div class="sidebar-section">
              <button type="button" class="nav-group-toggle js-group-toggle" data-group="views" aria-expanded="true" aria-controls="group-views">
                <span>Представления</span>{chevron_svg}
              </button>
              <ul class="nav-list" id="group-views">
                <li><button type="button" class="nav-item js-view" data-view="overview" aria-pressed="true"><span>Обзор дня</span><span class="nav-count">{total_daily}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="new" aria-pressed="false"><span>Новые находки</span><span class="nav-count">{len(daily.new_finds)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="growing" aria-pressed="false"><span>Растущие</span><span class="nav-count">{len(daily.growing)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="catalog" aria-pressed="false"><span>Весь каталог</span><span class="nav-count">{len(catalog)}</span></button></li>
                <li><button type="button" class="nav-item js-view" data-view="saved" aria-pressed="false"><span>Закладки</span><span class="nav-count" id="saved-count">0</span></button></li>
                <li><a class="nav-item" href="/status"><span>Статус базы</span><span class="nav-count">{sys_totals['runs']}</span></a></li>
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
                <span class="day-summary">{_esc(daily.target_date)} · <span id="visible-summary">{len(catalog)} в базе</span></span>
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
              <div class="section-bar"><h2 id="sec-catalog-title">Весь каталог</h2><span id="cnt-catalog">{len(catalog)}</span></div>
              {catalog_block}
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

        <script>
        (() => {{
          const KEY = "atlas_saved_repo_ids_v1";
          const loadSaved = () => {{
            try {{
              const raw = JSON.parse(localStorage.getItem(KEY) || "[]");
              return new Set(Array.isArray(raw) ? raw.map(Number) : []);
            }} catch {{ return new Set(); }}
          }};
          const persistSaved = (set) => {{
            try {{ localStorage.setItem(KEY, JSON.stringify([...set])); }} catch {{}}
          }};

          let saved = loadSaved();
          let view = "overview";
          let activeCat = "{_esc(active_cat, fallback='')}";
          let activeLang = "";

          const searchInput = document.getElementById("search-input");
          const sortSelect = document.getElementById("sort-select");
          const viewTitle = document.getElementById("view-title");
          const exportBar = document.getElementById("saved-export-bar");
          const secNew = document.getElementById("sec-new");
          const secGrow = document.getElementById("sec-growing");
          const secCat = document.getElementById("sec-catalog");
          const secCatTitle = document.getElementById("sec-catalog-title");
          const savedCountEl = document.getElementById("saved-count");

          // Q19: Focus search on "/"
          document.addEventListener("keydown", (ev) => {{
            if (ev.key === "/" && document.activeElement !== searchInput && !["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) {{
              ev.preventDefault();
              searchInput.focus();
              searchInput.select();
            }} else if (ev.key === "Escape") {{
              if (document.getElementById("peek-drawer").classList.contains("is-open")) {{
                closePeek();
              }} else if (document.activeElement === searchInput) {{
                searchInput.blur();
              }}
            }}
          }});

          const syncSaveButtons = () => {{
            savedCountEl.textContent = String(saved.size);
            document.querySelectorAll(".js-save-btn").forEach((btn) => {{
              const id = Number(btn.dataset.repoId);
              btn.setAttribute("aria-pressed", saved.has(id) ? "true" : "false");
            }});
          }};

          const sortList = (ul, mode) => {{
            if (!ul || mode === "default") return;
            const items = [...ul.querySelectorAll(":scope > .feed-row")];
            items.sort((a, b) => {{
              if (mode === "stars") return Number(b.dataset.stars) - Number(a.dataset.stars);
              if (mode === "delta") return Number(b.dataset.delta) - Number(a.dataset.delta) || Number(b.dataset.stars) - Number(a.dataset.stars);
              if (mode === "created") return (b.dataset.created || "").localeCompare(a.dataset.created || "");
              return 0;
            }});
            items.forEach((el) => ul.appendChild(el));
          }};

          const applyState = () => {{
            const q = (searchInput.value || "").trim().toLowerCase();
            const titles = {{
              overview: "Обзор дня",
              new: "Новые находки",
              growing: "Растущие проекты",
              catalog: "Весь каталог",
              saved: "Закладки",
            }};
            viewTitle.textContent = titles[view] || "Обзор дня";
            exportBar.hidden = view !== "saved";

            secNew.hidden = !(view === "overview" || view === "new");
            secGrow.hidden = !(view === "overview" || view === "growing");
            secCat.hidden = !(view === "catalog" || view === "saved");
            secCatTitle.textContent = view === "saved" ? "Сохранённые проекты" : "Весь каталог";

            const sortMode = sortSelect.value;
            sortList(document.getElementById("list-new"), sortMode);
            sortList(document.getElementById("list-growing"), sortMode);
            sortList(document.getElementById("list-catalog"), sortMode);

            let cNew = 0, cGrow = 0, cCat = 0;
            document.querySelectorAll(".feed-row").forEach((row) => {{
              const id = Number(row.dataset.repoId);
              const matchQ = !q || (row.dataset.search || "").includes(q);
              const matchCat = !activeCat || (row.dataset.category || "") === activeCat;
              const matchLang = !activeLang || (row.dataset.language || "") === activeLang;
              const matchSaved = view !== "saved" || saved.has(id);
              const show = matchQ && matchCat && matchLang && matchSaved;
              row.hidden = !show;
              if (show) {{
                if (row.closest("#list-new")) cNew += 1;
                if (row.closest("#list-growing")) cGrow += 1;
                if (row.closest("#list-catalog")) cCat += 1;
              }}
            }});
            document.getElementById("cnt-new").textContent = String(cNew);
            document.getElementById("cnt-growing").textContent = String(cGrow);
            document.getElementById("cnt-catalog").textContent = String(cCat);
            if (typeof runAutoTranslateVisible === "function" && autoTranslate) runAutoTranslateVisible();
          }};

          document.querySelectorAll(".js-view").forEach((btn) => {{
            btn.addEventListener("click", () => {{
              view = btn.dataset.view;
              document.querySelectorAll(".js-view").forEach((b) => b.setAttribute("aria-pressed", b === btn ? "true" : "false"));
              applyState();
            }});
          }});

          document.querySelectorAll(".js-cat").forEach((btn) => {{
            btn.addEventListener("click", () => {{
              activeCat = btn.dataset.cat || "";
              document.querySelectorAll(".js-cat").forEach((b) => b.setAttribute("aria-pressed", b === btn ? "true" : "false"));
              applyState();
            }});
          }});

          document.querySelectorAll(".js-lang").forEach((btn) => {{
            btn.addEventListener("click", () => {{
              activeLang = btn.dataset.lang || "";
              document.querySelectorAll(".js-lang").forEach((b) => b.setAttribute("aria-pressed", b === btn ? "true" : "false"));
              applyState();
            }});
          }});

          searchInput.addEventListener("input", applyState);
          sortSelect.addEventListener("change", applyState);

          // Q24: Bookmarks export (Markdown & JSON)
          const collectSavedRows = () => {{
            const seen = new Set();
            const out = [];
            document.querySelectorAll("#list-catalog .feed-row").forEach((row) => {{
              const id = Number(row.dataset.repoId);
              if (saved.has(id) && !seen.has(id)) {{
                seen.add(id);
                out.push({{
                  repo_id: id,
                  full_name: row.dataset.fullName,
                  html_url: row.dataset.url,
                  stars: Number(row.dataset.stars),
                  language: row.dataset.language || null,
                  category: row.dataset.category || null,
                }});
              }}
            }});
            return out;
          }};

          const downloadBlob = (filename, content, mime) => {{
            const blob = new Blob([content], {{ type: mime }});
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = filename;
            a.click();
            URL.revokeObjectURL(url);
          }};

          document.getElementById("export-json").addEventListener("click", () => {{
            downloadBlob("atlas-bookmarks.json", JSON.stringify(collectSavedRows(), null, 2), "application/json");
          }});

          document.getElementById("export-md").addEventListener("click", () => {{
            const items = collectSavedRows();
            const lines = ["# Закладки Atlas", ""];
            items.forEach((it) => lines.push(`- [${{it.full_name}}](${{it.html_url}}) — ★ ${{it.stars}}${{it.language ? " · " + it.language : ""}}`));
            downloadBlob("atlas-bookmarks.md", lines.join("\\n"), "text/markdown");
          }});

          // Q21: Side Peek Drawer
          const drawer = document.getElementById("peek-drawer");
          const backdrop = document.getElementById("peek-backdrop");
          const peekBody = document.getElementById("peek-body");
          const peekPageLink = document.getElementById("peek-page-link");
          const peekGhLink = document.getElementById("peek-gh-link");

          const escHtml = (s) => String(s ?? "—").replace(/[&<>"']/g, (c) => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));

          const closePeek = () => {{
            drawer.classList.remove("is-open");
            backdrop.classList.remove("is-open");
            drawer.setAttribute("aria-hidden", "true");
          }};

          document.getElementById("peek-close").addEventListener("click", closePeek);
          backdrop.addEventListener("click", closePeek);

          const openPeek = async (repoId) => {{
            drawer.classList.add("is-open");
            backdrop.classList.add("is-open");
            drawer.setAttribute("aria-hidden", "false");
            peekPageLink.href = `/project/${{repoId}}`;
            peekBody.innerHTML = '<p style="color:var(--muted);font-family:var(--mono);font-size:0.8rem;">Загрузка сведений из SQLite…</p>';
            try {{
              const resp = await fetch(`/api/projects/${{repoId}}`);
              if (!resp.ok) throw new Error("HTTP " + resp.status);
              const d = await resp.json();
              peekGhLink.href = d.html_url;
              const catLabels = {{ ai: "AI", python: "Python", automation: "Automation", alternatives: "Self-Hosted" }};
              const fmtNum = (n) => Number(n || 0).toLocaleString("ru-RU");
              const fmtDate = (iso) => {{
                if (!iso) return "—";
                const m = String(iso).match(/^(\\d{{4}})-(\\d{{2}})-(\\d{{2}})/);
                if (!m) return String(iso);
                const months = ["", "янв", "фев", "мар", "апр", "мая", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"];
                return `${{Number(m[3])}} ${{months[Number(m[2])]}} ${{m[1]}}`;
              }};
              const parts = String(d.full_name || "").split("/");
              const titleHtml = parts.length === 2
                ? `<span class="repo-owner">${{escHtml(parts[0])}}/</span>${{escHtml(parts[1])}}`
                : escHtml(d.full_name);

              const badges = [
                `<span class="stars-num" style="margin:0;">★ ${{fmtNum(d.stars)}}</span>`,
                d.category ? `<span class="cat-tag">${{escHtml(catLabels[d.category] || d.category)}}</span>` : "",
                d.language ? `<span class="lang-tag">${{escHtml(d.language)}}</span>` : "",
                d.license_spdx ? `<span class="cat-tag">${{escHtml(d.license_spdx)}}</span>` : "",
              ].filter(Boolean).join("");

              const splitDesc = (text) => {{
                const s = String(text || "Без описания").trim();
                const m = s.match(/^(.+?[.!?])\\s+(.+)$/);
                if (m && m[1].length <= 160) return [m[1], m[2]];
                return [s, ""];
              }};

              const renderDescBlock = (text) => {{
                const [lead, rest] = splitDesc(text);
                return `<p class="drawer-lead">${{escHtml(lead)}}</p>${{rest ? `<p class="drawer-desc">${{escHtml(rest)}}</p>` : ""}}`;
              }};

              const allTopics = d.topics || [];
              const visibleTopics = allTopics.slice(0, 5);
              const hiddenTopics = allTopics.slice(5);
              const topicPills = allTopics.length
                ? `<div class="topic-pills" id="peek-topics">
                    ${{visibleTopics.map((t) => `<span class="topic-pill">#${{escHtml(t)}}</span>`).join("")}}
                    ${{hiddenTopics.map((t) => `<span class="topic-pill js-extra-topic" hidden>#${{escHtml(t)}}</span>`).join("")}}
                    ${{hiddenTopics.length ? `<button type="button" class="topic-pill" id="peek-more-topics" style="cursor:pointer;color:var(--accent);border-color:var(--accent-border);">+${{hiddenTopics.length}} ещё</button>` : ""}}
                  </div>`
                : "";

              const histRows = (d.history || []).map((h) =>
                `<tr><td data-label="День UTC">${{escHtml(fmtDate(h.obs_day))}}</td><td data-label="Звёзды">${{fmtNum(h.stars)}}</td><td data-label="Пуш">${{escHtml(fmtDate(h.pushed_at))}}</td></tr>`
              ).join("");

              const reps = d.security_reports || [];
              const secBlock = reps.length
                ? `<div class="table-wrapper">
                    <table class="data-table">
                      <thead><tr><th scope="col">Охват</th><th scope="col">Статус</th><th scope="col">Итог</th></tr></thead>
                      <tbody>${{reps.map((r) => `<tr><td data-label="Охват">${{escHtml(r.scope)}}</td><td data-label="Статус">${{escHtml(r.status)}}</td><td data-label="Итог">${{escHtml(r.summary)}}</td></tr>`).join("")}}</tbody>
                    </table>
                  </div>`
                : `<div class="quiet-empty"><span>Отчётов безопасности для этого проекта пока нет.</span><span>0</span></div>`;

              const origDesc = d.clean_description || d.description || "Без описания";
              let ruDesc = d.description_ru || "";
              let showingRu = Boolean(ruDesc);

              peekBody.innerHTML = `
                <h2 class="drawer-title">${{titleHtml}}</h2>
                <div class="drawer-badges">${{badges}}</div>
                <div class="drawer-desc-wrap">
                  <div id="peek-desc-container">${{renderDescBlock(showingRu ? ruDesc : origDesc)}}</div>
                  <div style="display:flex;align-items:center;gap:0.6rem;margin-top:0.5rem;">
                    <button type="button" class="ctrl-btn" id="peek-translate-btn">${{showingRu ? "Показать оригинал" : "Перевести на русский"}}</button>
                    <span id="peek-translate-note" style="font-family:var(--mono);font-size:0.7rem;color:var(--muted);">${{showingRu ? "Автоперевод" : ""}}</span>
                  </div>
                </div>
                ${{topicPills}}
                <div class="prop-list">
                  <div class="prop-row"><span class="prop-key">Создан на GitHub</span><span class="prop-val">${{escHtml(fmtDate(d.created_at))}}</span></div>
                  <div class="prop-row"><span class="prop-key">Впервые в Atlas</span><span class="prop-val">${{escHtml(fmtDate(d.first_seen_day))}}</span></div>
                  <div class="prop-row"><span class="prop-key">Последний пуш</span><span class="prop-val">${{escHtml(fmtDate(d.pushed_at))}}</span></div>
                  <div class="prop-row"><span class="prop-key">Проверка версии</span><span class="prop-val">${{escHtml(d.security_status)}}</span></div>
                </div>
                <div class="section-bar"><h2>История снимков</h2><span>${{(d.history || []).length}} дн.</span></div>
                <div class="table-wrapper">
                  <table class="data-table">
                    <thead><tr><th scope="col">День UTC</th><th scope="col">Звёзды</th><th scope="col">Обновление</th></tr></thead>
                    <tbody>${{histRows}}</tbody>
                  </table>
                </div>
                <div class="section-bar"><h2>Отчёты безопасности</h2><span>${{reps.length}}</span></div>
                ${{secBlock}}
              `;

              const moreTopicsBtn = document.getElementById("peek-more-topics");
              if (moreTopicsBtn) {{
                moreTopicsBtn.addEventListener("click", () => {{
                  document.querySelectorAll(".js-extra-topic").forEach((el) => {{ el.hidden = false; }});
                  moreTopicsBtn.remove();
                }});
              }}

              const trBtn = document.getElementById("peek-translate-btn");
              const trContainer = document.getElementById("peek-desc-container");
              const trNote = document.getElementById("peek-translate-note");
              if (trBtn) {{
                trBtn.addEventListener("click", async () => {{
                  if (ruDesc) {{
                    showingRu = !showingRu;
                    trContainer.innerHTML = renderDescBlock(showingRu ? ruDesc : origDesc);
                    trBtn.textContent = showingRu ? "Показать оригинал" : "Перевести на русский";
                    trNote.textContent = showingRu ? "Автоперевод" : "";
                    return;
                  }}
                  trBtn.disabled = true;
                  trBtn.textContent = "Переводим…";
                  trNote.textContent = "";
                  try {{
                    const trResp = await fetch(`/api/projects/${{repoId}}/translate`, {{ method: "POST" }});
                    const trData = await trResp.json();
                    if (!trResp.ok) throw new Error(trData.detail || "Ошибка перевода");
                    ruDesc = trData.description_ru;
                    showingRu = true;
                    trContainer.innerHTML = renderDescBlock(ruDesc);
                    trBtn.textContent = "Показать оригинал";
                    trNote.textContent = trData.cached ? "Автоперевод · из кэша" : "Автоперевод";
                  }} catch (err) {{
                    trBtn.textContent = "Перевести на русский";
                    trNote.textContent = err.message;
                  }} finally {{
                    trBtn.disabled = false;
                  }}
                }});
              }}
            }} catch (err) {{
              peekBody.innerHTML = `<p style="color:var(--accent);">Не удалось загрузить карточку: ${{escHtml(err.message)}}</p>`;
            }}
          }};

          document.addEventListener("click", (ev) => {{
            const saveBtn = ev.target.closest(".js-save-btn");
            if (saveBtn) {{
              ev.stopPropagation();
              const id = Number(saveBtn.dataset.repoId);
              if (saved.has(id)) saved.delete(id);
              else saved.add(id);
              persistSaved(saved);
              syncSaveButtons();
              if (view === "saved") applyState();
              return;
            }}
            if (ev.target.closest(".js-ext-link")) return;

            const repoLink = ev.target.closest(".js-repo-link");
            if (repoLink && (ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.button === 1)) return;

            const row = ev.target.closest(".feed-row");
            if (row) {{
              if (repoLink) ev.preventDefault();
              openPeek(Number(row.dataset.repoId));
            }}
          }});

          // Collapsible sidebar groups (persisted in localStorage)
          const GROUPS_KEY = "atlas_sidebar_groups_v1";
          const loadGroups = () => {{
            try {{ return JSON.parse(localStorage.getItem(GROUPS_KEY) || "{{}}") || {{}}; }}
            catch {{ return {{}}; }}
          }};
          const groupState = loadGroups();
          document.querySelectorAll(".js-group-toggle").forEach((btn) => {{
            const key = btn.dataset.group;
            const list = document.getElementById(btn.getAttribute("aria-controls"));
            const setOpen = (open) => {{
              btn.setAttribute("aria-expanded", open ? "true" : "false");
              if (list) list.hidden = !open;
            }};
            if (key in groupState) setOpen(Boolean(groupState[key]));
            btn.addEventListener("click", () => {{
              const next = btn.getAttribute("aria-expanded") !== "true";
              setOpen(next);
              groupState[key] = next;
              try {{ localStorage.setItem(GROUPS_KEY, JSON.stringify(groupState)); }} catch {{}}
            }});
          }});

          // Auto-translate toggle in top-left (persisted in localStorage, cached in SQLite)
          const AUTO_TR_KEY = "atlas_auto_translate_v1";
          const autoTrBtn = document.getElementById("auto-translate-toggle");
          let autoTranslate = false;
          try {{ autoTranslate = localStorage.getItem(AUTO_TR_KEY) === "1"; }} catch {{}}
          const inFlight = new Set();

          const syncAutoTranslateUI = () => {{
            if (!autoTrBtn) return;
            autoTrBtn.setAttribute("aria-pressed", autoTranslate ? "true" : "false");
            autoTrBtn.textContent = autoTranslate ? "RU: Вкл" : "RU: Выкл";
            autoTrBtn.style.borderColor = autoTranslate ? "var(--accent-border)" : "";
            autoTrBtn.style.color = autoTranslate ? "var(--accent)" : "";
          }};

          const runAutoTranslateVisible = async () => {{
            const rows = [...document.querySelectorAll(".feed-row")];
            for (const row of rows) {{
              const descEl = row.querySelector(".row-line2");
              if (!descEl) continue;
              if (!autoTranslate) {{
                descEl.textContent = row.dataset.descOrig || descEl.textContent;
                continue;
              }}
              if (row.dataset.descRu) {{
                descEl.textContent = row.dataset.descRu;
                continue;
              }}
              if (row.hidden || row.closest("section")?.hidden) continue;
              const id = Number(row.dataset.repoId);
              if (inFlight.has(id)) continue;
              inFlight.add(id);
              try {{
                const resp = await fetch(`/api/projects/${{id}}/translate`, {{ method: "POST" }});
                if (resp.ok) {{
                  const data = await resp.json();
                  const shortRu = (data.description_ru || "").length > 140
                    ? data.description_ru.slice(0, 139).trimEnd() + "…"
                    : (data.description_ru || "");
                  document.querySelectorAll(`.feed-row[data-repo-id="${{id}}"]`).forEach((r) => {{
                    r.dataset.descRu = shortRu;
                    if (autoTranslate) {{
                      const p = r.querySelector(".row-line2");
                      if (p) p.textContent = shortRu;
                    }}
                  }});
                }}
              }} catch {{}} finally {{
                inFlight.delete(id);
              }}
            }}
          }};

          if (autoTrBtn) {{
            autoTrBtn.addEventListener("click", () => {{
              autoTranslate = !autoTranslate;
              try {{ localStorage.setItem(AUTO_TR_KEY, autoTranslate ? "1" : "0"); }} catch {{}}
              syncAutoTranslateUI();
              runAutoTranslateVisible();
            }});
          }}

          syncAutoTranslateUI();
          syncSaveButtons();
          applyState();
          if (autoTranslate) runAutoTranslateVisible();
        }})();
        </script>
        """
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
              <td data-label="День UTC">{_esc(h['obs_day'])}</td>
              <td data-label="Звёзды">{_fmt_int(h['stars'])}</td>
              <td data-label="Имя на дату">{_esc(h['observed_full_name'])}</td>
              <td data-label="Обновление кода">{_esc(h['pushed_at'])}</td>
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
        <main id="main-content" tabindex="-1" style="max-width:960px;width:100%;margin-inline:auto;padding:1.5rem 1.25rem;flex:1;">
          <div class="content-head" style="margin-bottom:0.4rem;">
            <h1 style="font-size:1.35rem;">{full_name}</h1>
            <button type="button" class="ctrl-btn js-save-btn" data-repo-id="{repo_id}" aria-pressed="false">
              {_BOOKMARK_SVG}<span class="js-save-text">В закладки</span>
            </button>
          </div>
          <p style="margin:0 0 1.25rem;color:var(--ink-secondary);font-size:0.92rem;max-width:74ch;">{desc}</p>

          <div class="meta-grid meta-grid-4">
            <div class="meta-cell"><div class="meta-label">Звёзды</div><div class="meta-val">{_fmt_int(detail['stars'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Язык</div><div class="meta-val">{_esc(detail.get('language'))}</div></div>
            <div class="meta-cell"><div class="meta-label">Категория</div><div class="meta-val">{_esc(detail.get('category'))}</div></div>
            <div class="meta-cell"><div class="meta-label">Лицензия</div><div class="meta-val">{_esc(detail.get('license_spdx'))}</div></div>
            <div class="meta-cell"><div class="meta-label">Создан на GitHub</div><div class="meta-val">{_esc(detail.get('created_at'))}</div></div>
            <div class="meta-cell"><div class="meta-label">Впервые в Atlas</div><div class="meta-val">{_esc(detail.get('first_seen_day'))}</div></div>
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
        <script>
        (() => {{
          const KEY = "atlas_saved_repo_ids_v1";
          const btn = document.querySelector(".js-save-btn");
          if (!btn) return;
          const id = Number(btn.dataset.repoId);
          const load = () => {{
            try {{ return new Set((JSON.parse(localStorage.getItem(KEY) || "[]") || []).map(Number)); }}
            catch {{ return new Set(); }}
          }};
          const sync = (set) => {{
            const active = set.has(id);
            btn.setAttribute("aria-pressed", active ? "true" : "false");
            const labelEl = btn.querySelector(".js-save-text");
            if (labelEl) labelEl.textContent = active ? "Сохранено" : "В закладки";
          }};
          let saved = load();
          sync(saved);
          btn.addEventListener("click", () => {{
            if (saved.has(id)) saved.delete(id);
            else saved.add(id);
            try {{ localStorage.setItem(KEY, JSON.stringify([...saved])); }} catch {{}}
            sync(saved);
          }});
        }})();
        </script>
        """
        return _render_shell(str(detail["full_name"]), topbar_right, main_html)

    @app.get("/status", response_class=HTMLResponse)
    def status_page() -> str:
        conn = _open_conn()
        try:
            st = storage.fetch_system_status(conn)
        finally:
            conn.close()

        totals = st["totals"]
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
        <main id="main-content" tabindex="-1" style="max-width:1040px;width:100%;margin-inline:auto;padding:1.5rem 1.25rem;flex:1;">
          <div class="content-head">
            <h1>Статус базы SQLite <span class="day-summary">последний снимок: {_esc(totals['latest_observed_at'])}</span></h1>
          </div>

          <div class="meta-grid meta-grid-4">
            <div class="meta-cell"><div class="meta-label">Публичных проектов</div><div class="meta-val">{_fmt_int(totals['public_repositories'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Снимков звёзд</div><div class="meta-val">{_fmt_int(totals['snapshots'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Запусков (runs)</div><div class="meta-val">{_fmt_int(totals['runs'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Отчётов проверок</div><div class="meta-val">{_fmt_int(totals['security_reports'])}</div></div>
          </div>

          <div class="section-bar"><h2>Последние запуски</h2><span>{len(st['recent_runs'])}</span></div>
          <div tabindex="0" role="region" aria-labelledby="runs-cap" class="table-wrapper">
            <table class="data-table">
              <caption id="runs-cap">Журнал загрузок runs (UTC)</caption>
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
        return _render_shell("Статус базы", topbar_right, main_html)

    return app
