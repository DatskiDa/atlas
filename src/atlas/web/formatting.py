"""Formatting, escaping, and description helpers for the Atlas web interface."""

from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from fastapi import HTTPException

LANG_COLORS: dict[str, str] = {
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

CATEGORY_LABELS: dict[str, str] = {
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

# Matches surrogate/astral emoji ranges and dingbats/variation selectors while keeping Cyrillic/CJK/ASCII.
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


def short_ru_date(iso_day: str | None, *, year: bool = False) -> str:
    if not iso_day or len(iso_day) < 10:
        return "—"
    try:
        dt = datetime.strptime(iso_day[:10], "%Y-%m-%d")
        return f"{dt.day} {_MONTHS_RU[dt.month]}" + (f" {dt.year}" if year else "")
    except ValueError:
        return iso_day[:10]


def human_utc_datetime(iso_ts: object) -> str:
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


def short_security_label(level: str) -> tuple[str, str]:
    return {
        "error": ("Ошибка проверки", "sec-tag is-warn"),
        "warning": ("Предупреждение", "sec-tag is-warn"),
        "critical": ("Критическая находка", "sec-tag is-warn"),
        "no_findings": ("Без находок", "sec-tag is-ok"),
    }.get(level, ("Не проверено", "sec-tag"))


def esc(value: object, fallback: str = "—") -> str:
    if value is None or value == "":
        return fallback
    return html.escape(str(value), quote=True)


def fmt_int(value: object) -> str:
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "—"


def validate_date_param(raw: str | None) -> str | None:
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
