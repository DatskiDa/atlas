"""Command-line entry point for Atlas Stage 1."""

from __future__ import annotations

import argparse
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Sequence

from atlas import dependencies, discovery, feed, releases, security, storage
from compass.validation import RejectedRecord, validate_batch
from voyager.github import (
    DEFAULT_QUERY,
    FetchFailure,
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


@dataclass(frozen=True)
class RunResult:
    run_id: str
    observed_at: str
    accepted: int
    rejections: list[RejectedRecord]
    failures: tuple[FetchFailure, ...] = ()


def _save_batch(
    db_path: Path | str,
    run_id: str,
    observed_at: str,
    query: str,
    raw_items: list[dict[str, object]],
    failures: tuple[FetchFailure, ...] = (),
) -> RunResult:
    result = validate_batch(raw_items)
    unavailable = {item.repo_id for item in failures if item.unavailable}

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        storage.save_run(
            conn=conn,
            run_id=run_id,
            observed_at=observed_at,
            query=query,
            records=result.accepted,
            hidden_ids=result.hidden_ids | unavailable,
            failures=failures,
            rejections=result.rejected,
        )
    finally:
        conn.close()

    return RunResult(run_id, observed_at, len(result.accepted), result.rejected, failures)


def run_once(
    db_path: Path | str = DEFAULT_DB_PATH,
    query: str = DEFAULT_QUERY,
    limit: int = 10,
    run_id: str | None = None,
    observed_at: str | None = None,
    fetcher: Callable[[str, int], list[dict[str, object]]] | None = None,
) -> RunResult:
    """Run one fetch-validate-store cycle and return the validated batch summary."""
    actual_run_id = run_id or uuid.uuid4().hex
    actual_observed_at = observed_at or utc_now_iso()
    actual_fetcher = fetcher or search_repositories

    raw_items = actual_fetcher(query, limit)
    return _save_batch(db_path, actual_run_id, actual_observed_at, query, raw_items)


def refresh_known(
    db_path: Path | str = DEFAULT_DB_PATH,
    run_id: str | None = None,
    observed_at: str | None = None,
    fetcher: Callable[[list[int]], list[dict[str, object]]] | None = None,
    *, daily_limit: int | None = None,
) -> RunResult:
    """Refresh snapshots for all repository IDs already present in SQLite."""
    actual_run_id = run_id or uuid.uuid4().hex
    actual_observed_at = observed_at or utc_now_iso()

    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        if daily_limit is None:
            known_ids = storage.list_known_repo_ids(conn)
        else:
            known_ids = storage.daily_refresh_ids(conn, actual_observed_at[:10], daily_limit)
    finally:
        conn.close()

    if not known_ids:
        return RunResult(actual_run_id, actual_observed_at, 0, [])

    failures: list[FetchFailure] = []
    if fetcher is None:
        raw_items = fetch_repositories_by_ids(known_ids, on_failure=failures.append)
    else:
        raw_items = fetcher(known_ids)
    return _save_batch(
        db_path, actual_run_id, actual_observed_at, REFRESH_QUERY, raw_items, tuple(failures)
    )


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
            lines.append(f"{idx}. {full_name}  [id: {item.get('repo_id', '—')} | stars: {stars} | pushed_at: {pushed_at}]")
            lines.append(f"   {description}")
            lines.append(f"   {url}")

    if rejected_records:
        lines.append("")
        lines.append("Причины отклонения Compass:")
        for rec in rejected_records:
            lines.append(f"- запись #{rec.index} [{rec.field}]: {rec.reason}")

    return "\n".join(lines)


def _format_feed_item_meta(item: feed.FeedItem, include_delta: bool = False) -> str:
    parts = [f"stars: {item.stars}"]
    if include_delta and item.stars_delta is not None:
        parts.append(f"+{item.stars_delta}")
    if item.language:
        parts.append(f"lang: {sanitize_text(item.language)}")
    if item.category:
        parts.append(f"cat: {sanitize_text(item.category)}")
    if item.license_spdx:
        parts.append(f"lic: {sanitize_text(item.license_spdx)}")
    return " | ".join(parts)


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
            meta = _format_feed_item_meta(item, include_delta=False)
            lines.append(f"{idx}. {sanitize_text(item.full_name)}  [{meta}]")
            lines.append(f"   {sanitize_text(item.description)}")
            lines.append(f"   Почему в ленте: {sanitize_text(item.selection_reason)}")
            lines.append(f"   Проверка: {sanitize_text(item.security_status)} | {sanitize_text(item.html_url)}")

    lines.append("")
    lines.append("## Растущие проекты")

    if not daily_feed.growing:
        lines.append("Нет проектов с подтверждённым ростом за сутки.")
    else:
        for idx, item in enumerate(daily_feed.growing, start=1):
            meta = _format_feed_item_meta(item, include_delta=True)
            lines.append(f"{idx}. {sanitize_text(item.full_name)}  [{meta}]")
            lines.append(f"   {sanitize_text(item.description)}")
            lines.append(f"   Почему в ленте: {sanitize_text(item.selection_reason)}")
            lines.append(f"   Проверка: {sanitize_text(item.security_status)} | {sanitize_text(item.html_url)}")

    return "\n".join(lines)


def format_discovery_output(
    items: list[dict[str, object]],
    result: discovery.DiscoveryResult,
) -> str:
    """Format terminal output for a multi-profile Discovery Engine run."""
    profiles_label = ", ".join(result.completed_profiles) if result.completed_profiles else "нет"
    lines = [
        "Atlas · Discovery Engine (обнаружение публичных проектов GitHub)",
        f"Профили: {profiles_label}",
        f"Время наблюдения (UTC): {result.observed_at}",
        (
            f"Сохранено: {result.accepted} "
            f"(новых: {result.newly_discovered}, обновлено: {result.updated_existing}) | "
            f"Отфильтровано как шум: {len(result.filtered_noise)} | "
            f"Отклонено Compass: {len(result.rejections)}"
        ),
        "",
    ]

    if not items:
        lines.append("Подходящих репозиториев не найдено.")
    else:
        for idx, item in enumerate(items, start=1):
            full_name = sanitize_text(str(item["full_name"]))
            description = sanitize_text(item["description"] if item["description"] is not None else None)
            stars = item["stars"]
            lang = sanitize_text(str(item["language"])) if item.get("language") else "—"
            profile_tag = sanitize_text(str(item["discovery_profile"])) if item.get("discovery_profile") else "—"
            url = sanitize_text(str(item["html_url"]))
            lines.append(
                f"{idx}. {full_name}  [id: {item.get('repo_id', '—')} | stars: {stars} | lang: {lang} | profile: {profile_tag}]"
            )
            lines.append(f"   {description}")
            lines.append(f"   {url}")

    if result.filtered_noise:
        lines.append("")
        lines.append("Отфильтровано как шум:")
        for rec in result.filtered_noise:
            lines.append(f"- {sanitize_text(rec.full_name)} [id: {rec.repo_id}]: {rec.reason}")

    if result.rejections:
        lines.append("")
        lines.append("Причины отклонения Compass:")
        for rec in result.rejections:
            lines.append(f"- запись #{rec.index} [{rec.field}]: {rec.reason}")

    return "\n".join(lines)


def check_project(db_path: str, repo_id: int, filename: str, asset_path: Path | None = None) -> int:
    """Check one public project's dependency manifest or a specific release asset."""
    conn = storage.connect(db_path)
    try:
        storage.init_db(conn)
        row = conn.execute(
            "SELECT full_name FROM repositories JOIN public_repositories USING (repo_id) "
            "WHERE repo_id = ?", (repo_id,),
        ).fetchone()
        if row is None:
            raise dependencies.CheckError("Нужен известный Atlas публичный проект.")
        if asset_path is not None:
            asset = releases.latest_asset(repo_id, row["full_name"], asset_path.name)
            status, summary = releases.scan_asset(asset, asset_path)
            security.save_security_report(conn, security.SecurityReport(
                uuid.uuid4().hex, repo_id, asset.commit, "release_file",
                utc_now_iso(), asset.scope, status, summary,
            ))
            print(sanitize_text(f"{asset.commit} · {asset.scope} · {status} · {summary}"))
            if status == "error":
                return 1
            return 2 if status in ("critical", "warning") else 0
        raw = dependencies.public_head(repo_id, row["full_name"])
        batch = validate_batch([raw])
        if not batch.accepted:
            raise dependencies.CheckError("Метаданные не прошли проверку Compass.")
        observed = utc_now_iso()
        try:
            content = dependencies.read_manifest(raw, filename)
            status, summary = dependencies.check_osv(filename, content)
        except dependencies.CheckError as exc:
            status, summary = "error", str(exc)
        report = security.SecurityReport(
            uuid.uuid4().hex, repo_id, raw["commit_sha"], "dependencies",
            utc_now_iso(), filename, status, summary,
        )
        storage.save_run(conn, uuid.uuid4().hex, observed, "check:dependencies",
                         batch.accepted, [], report=report)
        print(sanitize_text(f"{row['full_name']} @ {report.version_ref} · "
                            f"{filename} · {status} · {summary}"))
        return 1 if status == "error" else 0
    except dependencies.CheckError as exc:
        print(f"Проверка не выполнена: {sanitize_text(str(exc))}", file=sys.stderr)
        return 1
    finally:
        conn.close()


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
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--check-dependencies", type=int, metavar="REPO_ID",
        help="Проверить версии из манифеста или lock-файла публичного проекта через OSV.",
    )
    parser.add_argument("--manifest", choices=dependencies.MANIFESTS)
    modes.add_argument("--check-release", type=int, metavar="REPO_ID",
                       help="Сверить локальный файл последнего релиза с GitHub и проверить через AMSI.")
    parser.add_argument("--file", type=Path, help="Путь к локальному файлу релиза.")
    modes.add_argument(
        "--serve",
        action="store_true",
        help="Запустить локальный веб-интерфейс Atlas (FastAPI + Uvicorn, только чтение SQLite).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Хост для --serve (по умолчанию 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Порт для --serve (по умолчанию 8000).",
    )
    modes.add_argument(
        "--discover",
        action="store_true",
        help="Запустить Discovery Engine по профилям поиска (новые и растущие проекты).",
    )
    parser.add_argument(
        "--profile",
        action="append",
        choices=discovery.PROFILE_NAMES,
        help="Ограничить --discover выбранным профилем (можно указать несколько раз).",
    )
    parser.add_argument(
        "--per-profile",
        type=int,
        default=10,
        help="Максимум репозиториев на один профиль при --discover (от 1 до 10).",
    )
    parser.add_argument(
        "--no-noise-filter",
        action="store_true",
        help="Отключить фильтр шума (клоны, awesome-списки) при --discover.",
    )
    parser.add_argument(
        "--category",
        choices=discovery.CATEGORY_NAMES,
        help="Отфильтровать просмотр --feed по категории (ai, python, automation, alternatives).",
    )
    modes.add_argument(
        "--refresh-known",
        action="store_true",
        help="Обновить снимки для всех уже известных repo_id из локальной базы.",
    )
    modes.add_argument(
        "--history",
        metavar="YYYY-MM-DD",
        help="Показать суточную историю звёзд за указанный календарный день UTC.",
    )
    modes.add_argument(
        "--feed",
        metavar="YYYY-MM-DD",
        help="Собрать дневную ленту (новые находки и растущие проекты) за день UTC.",
    )
    modes.add_argument(
        "--publish-feed",
        metavar="YYYY-MM-DD",
        help="Зафиксировать дневную подборку в локальной базе для ограничения повторов.",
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

    if args.manifest and args.check_dependencies is None:
        parser.error("--manifest требует --check-dependencies")
    if (args.check_release is None) != (args.file is None):
        parser.error("--check-release и --file используются вместе")
    if args.profile and not args.discover:
        parser.error("--profile требует --discover")
    if args.no_noise_filter and not args.discover:
        parser.error("--no-noise-filter требует --discover")
    if args.category and not args.feed:
        parser.error("--category используется только с --feed")
    if args.check_release is not None:
        return check_project(args.db, args.check_release, args.file.name, args.file)
    if args.check_dependencies is not None:
        return check_project(args.db, args.check_dependencies, args.manifest or "requirements.txt")

    if args.serve:
        try:
            import uvicorn
            from atlas.web import create_app
        except ImportError as exc:
            print(
                "Для --serve установите зависимости: pip install -r requirements.txt",
                file=sys.stderr,
            )
            print(f"Подробности: {exc}", file=sys.stderr)
            return 1
        app = create_app(db_path=args.db)
        uvicorn.run(app, host=args.host, port=args.port)
        return 0

    if args.discover:
        try:
            selected_profiles = discovery.resolve_profiles(args.profile, per_profile=args.per_profile)
            disc_result = discovery.discover_repositories(
                db_path=args.db,
                profiles=selected_profiles,
                apply_noise_filter=not args.no_noise_filter,
            )
        except (VoyagerError, ValueError) as exc:
            print(f"Ошибка Discovery Engine: {sanitize_text(str(exc))}", file=sys.stderr)
            print("Предыдущие данные в локальной базе не изменены.", file=sys.stderr)
            return 1

        if disc_result.completed_profiles:
            conn = storage.connect(args.db)
            try:
                items = storage.fetch_run_items(conn, disc_result.run_id)
            finally:
                conn.close()
            print(format_discovery_output(items, disc_result))

        skipped = 0
        for pf in disc_result.failed_profiles:
            if pf.attempted:
                print(
                    f"Discovery · профиль {pf.profile}: {sanitize_text(pf.reason)}",
                    file=sys.stderr,
                )
            else:
                skipped += 1
        if skipped:
            print(f"Без запроса осталось профилей: {skipped}", file=sys.stderr)

        if not disc_result.completed_profiles:
            print("Предыдущие данные в локальной базе не изменены.", file=sys.stderr)
            return 1
        return 2 if disc_result.failed_profiles else 0

    day = args.publish_feed or args.feed
    if day is not None:
        try:
            parsed = datetime.strptime(day, "%Y-%m-%d")
            if parsed.date().isoformat() != day or args.cooldown_days < 0:
                raise ValueError
        except ValueError:
            print("Укажите дату YYYY-MM-DD и неотрицательное число дней.", file=sys.stderr)
            return 1

        conn = storage.connect(args.db)
        try:
            storage.init_db(conn)
            if args.publish_feed:
                daily_feed = feed.publish_daily_feed(conn, day, cooldown_days=args.cooldown_days)
            else:
                daily_feed = feed.read_daily_feed(
                    conn, day, cooldown_days=args.cooldown_days, category=args.category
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

    try:
        if args.refresh_known:
            result = refresh_known(db_path=args.db)
            query = REFRESH_QUERY
            if not result.accepted and not result.rejections and not result.failures:
                print("В локальной базе пока нет известных проектов для обновления.")
                return 0
        else:
            query = args.query
            result = run_once(db_path=args.db, query=query, limit=args.limit)
    except (VoyagerError, ValueError) as exc:
        print(f"Ошибка загрузки: {sanitize_text(str(exc))}", file=sys.stderr)
        print("Предыдущие данные в локальной базе не изменены.", file=sys.stderr)
        return 1

    conn = storage.connect(args.db)
    try:
        items = storage.fetch_run_items(conn, result.run_id)
    finally:
        conn.close()

    print(format_output(
        items, observed_at=result.observed_at, query=query,
        rejected_count=len(result.rejections), rejected_records=result.rejections,
    ))
    skipped = 0
    for failure in result.failures:
        if failure.attempted:
            print(f"Voyager · ID {failure.repo_id}: {sanitize_text(failure.reason)}", file=sys.stderr)
        else:
            skipped += 1
    if skipped:
        print(f"Без запроса осталось проектов: {skipped}", file=sys.stderr)
    return 2 if result.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
