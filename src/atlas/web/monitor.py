"""HTML rendering for Atlas Monitor and database status pages."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from atlas.web.components import render_shell
from atlas.web.formatting import esc, fmt_int, human_utc_datetime


def render_monitor(st: dict[str, Any]) -> str:
    public = st["totals"]["public_repositories"]
    fresh = st["fresh"]
    pct = st["success_pct"]
    success = f"{pct:g}% · {st['successes']} из {st['finished']}" if pct is not None else "Нет замера"
    growth = st["growth"]
    today = growth[-1] if growth and growth[-1]["day"] == st["day"] else {}
    peak = growth[-1]["total"] if growth else 1
    bars = "".join(
        f'<div class="growth-day" title="{r["day"]} · всего {r["total"]} · новых {r["added"]} · обновлено {r["updated"]}">'
        f'<span>{fmt_int(r["total"])}</span>'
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
          <td data-label="Начало UTC">{esc(run['started_at'])}</td>
          <td data-label="Этап">{esc(stages.get(run['stage']))}</td>
          <td data-label="Длительность">{duration}</td>
          <td data-label="Результат">{state}</td></tr>""")
    history = "".join(attempts) or '<tr><td colspan="4">История появится после следующего ежедневного сбора.</td></tr>'

    def quota(name: str) -> str:
        value = st["quotas"].get(name)
        if not value:
            return "Нет замера"
        if value["Reset"] <= datetime.now(timezone.utc).timestamp():
            return "Замер устарел"
        return f'{fmt_int(value["Remaining"])} из {fmt_int(value["Limit"])}'

    cells = [
        ("Снимки сегодня", f"{fmt_int(fresh)} из {fmt_int(public)}"),
        ("Без снимка", fmt_int(public - fresh)),
        ("Новых проектов", fmt_int(today.get("added", 0))),
        ("Обновлено", fmt_int(today.get("updated", 0))),
        ("Успешные сборы", success),
        ("Последний снимок", human_utc_datetime(st["latest_snapshot"])),
        ("GitHub · основные", quota("core")),
        ("GitHub · поиск", quota("search")),
    ]
    metrics = "".join(
        f'<div class="meta-cell"><div class="meta-label">{key}</div><div class="meta-val">{esc(value)}</div></div>'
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


def render_status_page(st: dict[str, Any]) -> str:
    totals = st["totals"]
    monitor_html = render_monitor(st)
    runs_rows = "".join(
        f"""<tr>
              <td data-label="Время UTC">{esc(r['observed_at'])}</td>
              <td data-label="Запрос / режим">{esc(r['query'])}</td>
              <td data-label="Принято">{esc(r['accepted'])}</td>
              <td data-label="Отклонено">{esc(r['rejected'])}</td>
              <td data-label="Run ID">{esc(str(r['run_id'])[:12])}</td>
            </tr>"""
        for r in st["recent_runs"]
    ) or '<tr><td colspan="5">Запусков пока нет.</td></tr>'

    ing_rows = "".join(
        f"""<tr>
              <td data-label="Время UTC">{esc(e['observed_at'])}</td>
              <td data-label="Repo ID">{esc(e['repo_id'])}</td>
              <td data-label="Запрос">{'да' if e['attempted'] else 'пропущен'}</td>
              <td data-label="HTTP">{esc(e['http_status'])}</td>
              <td data-label="Причина">{esc(e['reason'])}</td>
            </tr>"""
        for e in st["recent_ingestion_errors"]
    ) or '<tr><td colspan="5">Ошибок загрузки Voyager не зафиксировано.</td></tr>'

    val_rows = "".join(
        f"""<tr>
              <td data-label="Время UTC">{esc(v['observed_at'])}</td>
              <td data-label="Индекс">#{esc(v['record_index'])}</td>
              <td data-label="Поле">{esc(v['field_name'])}</td>
              <td data-label="Причина">{esc(v['reason'])}</td>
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
            <div class="meta-cell"><div class="meta-label">Публичных проектов</div><div class="meta-val">{fmt_int(totals['public_repositories'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Снимков звёзд</div><div class="meta-val">{fmt_int(totals['snapshots'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Пакетов</div><div class="meta-val">{fmt_int(totals['runs'])}</div></div>
            <div class="meta-cell"><div class="meta-label">Отчётов проверок</div><div class="meta-val">{fmt_int(totals['security_reports'])}</div></div>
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
    return render_shell("Atlas Monitor", topbar_right, main_html)
