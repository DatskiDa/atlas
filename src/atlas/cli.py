"""Command-line entry point for Atlas Stage 1."""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from atlas import storage
from compass.validation import validate_batch
from voyager.github import DEFAULT_QUERY, VoyagerError, search_repositories

DEFAULT_DB_PATH = Path("data") / "atlas.db"


def sanitize_text(text: str | None) -> str:
    """Remove control characters from untrusted external text before printing."""
    if not text:
        return "Без описания"
    cleaned = "".join(ch if (ch.isprintable() and ch not in "\r\n\t") else " " for ch in text)
    return " ".join(cleaned.split()) or "Без описания"


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_once(
    db_path: Path | str = DEFAULT_DB_PATH,
    query: str = DEFAULT_QUERY,
    limit: int = 10,
    run_id: str | None = None,
    observed_at: str | None = None,
    fetcher: Callable[[str, int], list[dict[str, object]]] | None = None,
) -> tuple[str, str, int, int]:
    """Run one fetch-validate-store cycle and return (run_id, observed_at, accepted, rejected)."""
    actual_run_id = run_id or uuid.uuid4().hex
    actual_observed_at = observed_at or utc_now_iso()
    actual_fetcher = fetcher or search_repositories

    raw_items = actual_fetcher(query, limit)
    result = validate_batch(raw_items)

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        storage.save_run(
            conn=conn,
            run_id=actual_run_id,
            observed_at=actual_observed_at,
            query=query,
            records=result.accepted,
            rejected_count=len(result.rejected),
        )
    finally:
        conn.close()

    return actual_run_id, actual_observed_at, len(result.accepted), len(result.rejected)


def format_output(
    items: list[dict[str, object]],
    observed_at: str,
    query: str,
    rejected_count: int,
) -> str:
    """Format terminal output for a single GitHub Search snapshot."""
    lines = [
        "Atlas · выборка публичных ИИ-репозиториев GitHub (не рейтинг роста)",
        f"Запрос: {query}",
        f"Время наблюдения (UTC): {observed_at}",
        f"Сохранено: {len(items)} | Отклонено Compass: {rejected_count}",
        "",
    ]

    if not items:
        lines.append("Подходящих репозиториев не найдено.")
        return "\n".join(lines)

    for idx, item in enumerate(items, start=1):
        full_name = sanitize_text(str(item["full_name"]))
        description = sanitize_text(item["description"] if item["description"] is not None else None)
        stars = item["stars"]
        pushed_at = item["pushed_at"] or "неизвестно"
        url = sanitize_text(str(item["html_url"]))
        lines.append(f"{idx}. {full_name}  [stars: {stars} | pushed_at: {pushed_at}]")
        lines.append(f"   {description}")
        lines.append(f"   {url}")

    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="atlas",
        description="Собрать до 10 публичных ИИ-репозиториев GitHub и сохранить снимок в SQLite.",
    )
    parser.add_argument(
        "--query",
        default=DEFAULT_QUERY,
        help="Поисковый запрос GitHub Search API.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Максимум репозиториев за запуск (от 1 до 10).",
    )
    parser.add_argument(
        "--db",
        default=str(DEFAULT_DB_PATH),
        help="Путь к файлу SQLite (по умолчанию data/atlas.db).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        run_id, observed_at, _accepted, rejected = run_once(
            db_path=args.db,
            query=args.query,
            limit=args.limit,
        )
    except (VoyagerError, ValueError) as exc:
        print(f"Ошибка загрузки: {exc}", file=sys.stderr)
        print("Предыдущие данные в локальной базе не изменены.", file=sys.stderr)
        return 1

    conn = storage.connect(args.db)
    try:
        items = storage.fetch_run_items(conn, run_id)
    finally:
        conn.close()

    print(format_output(items, observed_at=observed_at, query=args.query, rejected_count=rejected))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
