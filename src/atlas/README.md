# Atlas

Основной пакет приложения:

- `cli.py` — консольные команды сбора, обновления, ленты, проверок и запуска веб-сервера.
- `storage.py`, `schema.sql` — схема SQLite, транзакционная запись снимков и аналитические запросы.
- `discovery.py`, `catalog.py`, `daily.py`, `feed.py` — обнаружение проектов, формирование дневной ленты и ежедневный сбор.
- `security.py`, `dependencies.py`, `releases.py`, `check_worker.py` — изолированные проверки зависимостей (OSV) и файлов релиза (Windows AMSI).
- `web/` — веб-интерфейс и JSON API на FastAPI (`api.py`, `pages.py`, `components.py`, `formatting.py`, `monitor.py`), статика в `static/`.

Сетевая загрузка из GitHub API вынесена в пакет `voyager`, проверка входного контракта — в `compass`.
