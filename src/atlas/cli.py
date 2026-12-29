"""Command-line entry point for Atlas Stage 1."""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from atlas import feed, storage
from compass.validation import RejectedRecord, validate_batch
from voyager.github import (
    DEFAULT_QUERY,
    VoyagerError,
    fetch_repositories_by_ids,
    search_repositories,
)

DEFAULT_DB_PATH = Path("data") / "atlas.db"
REFRESH_QUERY = "refresh:known"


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
            hidden_ids=result.hidden_ids,
            rejected_count=len(result.rejected),
        )
    finally:
        conn.close()

    return actual_run_id, actual_observed_at, len(result.accepted), len(result.rejected)


def refresh_known(
    db_path: Path | str = DEFAULT_DB_PATH,
    run_id: str | None = None,
    observed_at: str | None = None,
    fetcher: Callable[[list[int]], list[dict[str, object]]] | None = None,
) -> tuple[str, str, int, int]:
    """Refresh snapshots for all repository IDs already present in SQLite."""
    actual_run_id = run_id or uuid.uuid4().hex
    actual_observed_at = observed_at or utc_now_iso()
    actual_fetcher = fetcher or fetch_repositories_by_ids

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        known_ids = storage.list_known_repo_ids(conn)
    finally:
        conn.close()

    if not known_ids:
        return actual_run_id, actual_observed_at, 0, 0

    raw_items = actual_fetcher(known_ids)
    result = validate_batch(raw_items)

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        storage.save_run(
            conn=conn,
            run_id=actual_run_id,
            observed_at=actual_observed_at,
            query=REFRESH_QUERY,
            records=result.accepted,
            hidden_ids=result.hidden_ids,
            rejected_count=len(result.rejected),
        )
    finally:
        conn.close()

    return actual_run_id, actual_observed_at, len(result.accepted), len(result.rejected)


def format_history_output(rows: list[dict[str, object]], target_date: str) -> str:
    """Format daily star delta history (target_date vs previous UTC calendar day)."""
    lines = [
        f"Atlas · суточная история звёзд (UTC день: {target_date})",
        "",
    ]

    if not rows:
        lines.append("За выбранный день и предыдущие сутки наблюдений нет.")
        return "\n".join(lines)

    for idx, row in enumerate(rows, start=1):
        full_name = sanitize_text(str(row["full_name"]))
        stars_today = row["stars_today"]
        delta = row["stars_delta"]
        stars_label = str(stars_today) if stars_today is not None else "нет данных"
        if delta is None:
            delta_label = "нет данных"
        else:
            delta_int = int(delta)
            delta_label = f"+{delta_int}" if delta_int > 0 else str(delta_int)

        line = f"{idx}. {full_name}  [stars: {stars_label} | delta 24h: {delta_label}]"
        if row["renamed"]:
            old_name = sanitize_text(str(row["prev_full_name"]))
            new_name = sanitize_text(str(row["today_full_name"]))
            line += f"  (переименован: {old_name} -> {new_name})"
        lines.append(line)
        lines.append(f"   {sanitize_text(str(row['html_url']))}")

    return "\n".join(lines)


def format_output(
    items: list[dict[str, object]],
    observed_at: str,
    query: str,
    rejected_count: int,
    rejected_records: Sequence[RejectedRecord] = (),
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
    else:
        for idx, item in enumerate(items, start=1):
            full_name = sanitize_text(str(item["full_name"]))
            description = sanitize_text(item["description"] if item["description"] is not None else None)
            stars = item["stars"]
            pushed_at = item["pushed_at"] or "неизвестно"
            url = sanitize_text(str(item["html_url"]))
            lines.append(f"{idx}. {full_name}  [stars: {stars} | pushed_at: {pushed_at}]")
            lines.append(f"   {description}")
            lines.append(f"   {url}")

    if rejected_records:
        lines.append("")
        lines.append("Причины отклонения Compass:")
        for rec in rejected_records:
            lines.append(f"- запись #{rec.index} [{rec.field}]: {rec.reason}")

    return "\n".join(lines)


def format_feed_output(daily_feed: feed.DailyFeed) -> str:
    """Format daily feed with separate new finds and growing project sections."""
    lines = [
        f"Atlas · ежедневная лента (UTC день: {daily_feed.target_date})",
        "",
        "## Новые находки",
    ]

    if not daily_feed.new_finds:
        lines.append("Нет новых находок за этот день.")
    else:
        for idx, item in enumerate(daily_feed.new_finds, start=1):
            lines.append(f"{idx}. {sanitize_text(item.full_name)}  [stars: {item.stars}]")
            lines.append(f"   {sanitize_text(item.description)}")
            lines.append(f"   Почему в ленте: {sanitize_text(item.selection_reason)}")
            lines.append(f"   Проверка: {item.security_status} | {sanitize_text(item.html_url)}")

    lines.append("")
    lines.append("## Растущие проекты")

    if not daily_feed.growing:
        lines.append("Нет проектов с подтверждённым ростом за сутки.")
    else:
        for idx, item in enumerate(daily_feed.growing, start=1):
            lines.append(
                f"{idx}. {sanitize_text(item.full_name)}  [stars: {item.stars} | +{item.stars_delta}]"
            )
            lines.append(f"   {sanitize_text(item.description)}")
            lines.append(f"   Почему в ленте: {sanitize_text(item.selection_reason)}")
            lines.append(f"   Проверка: {item.security_status} | {sanitize_text(item.html_url)}")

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
    parser.add_argument(
        "--refresh-known",
        action="store_true",
        help="Обновить снимки для всех уже известных repo_id из локальной базы.",
    )
    parser.add_argument(
        "--history",
        metavar="YYYY-MM-DD",
        help="Показать суточную историю звёзд за указанный календарный день UTC.",
    )
    parser.add_argument(
        "--feed",
        metavar="YYYY-MM-DD",
        help="Собрать дневную ленту (новые находки и растущие проекты) за день UTC.",
    )
    parser.add_argument(
        "--cooldown-days",
        type=int,
        default=7,
        help="Сколько дней не повторять уже показанный в ленте проект (по умолчанию 7).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.feed:
        try:
            datetime.strptime(args.feed, "%Y-%m-%d")
        except ValueError:
            print("Ошибка: дата для --feed должна быть в формате YYYY-MM-DD.", file=sys.stderr)
            return 1

        conn = storage.connect(args.db)
        try:
            storage.init_db(conn)
            daily_feed = feed.build_daily_feed(
                conn,
                target_date=args.feed,
                cooldown_days=args.cooldown_days,
                record_exposure=True,
            )
        finally:
            conn.close()

        print(format_feed_output(daily_feed))
        return 0

    if args.history:
        try:
            datetime.strptime(args.history, "%Y-%m-%d")
        except ValueError:
            print("Ошибка: дата для --history должна быть в формате YYYY-MM-DD.", file=sys.stderr)
            return 1

        conn = storage.connect(args.db)
        try:
            storage.init_db(conn)
            rows = storage.fetch_daily_history(conn, args.history)
        finally:
            conn.close()

        print(format_history_output(rows, target_date=args.history))
        return 0

    if args.refresh_known:
        try:
            run_id, observed_at, accepted, rejected = refresh_known(db_path=args.db)
        except (VoyagerError, ValueError) as exc:
            print(f"Ошибка обновления известных проектов: {exc}", file=sys.stderr)
            print("Предыдущие данные в локальной базе не изменены.", file=sys.stderr)
            return 1

        if accepted == 0 and rejected == 0:
            print("В локальной базе пока нет известных проектов для обновления.")
            return 0

        conn = storage.connect(args.db)
        try:
            items = storage.fetch_run_items(conn, run_id)
        finally:
            conn.close()

        print(format_output(items, observed_at=observed_at, query=REFRESH_QUERY, rejected_count=rejected))
        return 0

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
