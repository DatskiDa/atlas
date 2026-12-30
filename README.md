# ![Atlas — от сбора данных GitHub через Voyager и проверки в Compass до ежедневной ленты](docs/images/atlas.png)

Ежедневная подборка новых и быстро растущих репозиториев GitHub. У каждого проекта указано, почему он попал в ленту и сколько звёзд набрал за сутки.

## Интерфейс

### Обзор дня

[![Новые находки и прирост звёзд в ленте Atlas](docs/images/feed.png)](docs/images/feed.png)

### Каталог и карточка проекта

[![Проекты Data Engineering и открытая карточка Apache Superset](docs/images/catalog.png)](docs/images/catalog.png)

### Atlas Monitor

[![Свежесть данных, рост базы и журнал сборов](docs/images/monitor.png)](docs/images/monitor.png)

## Стек

| Задача | Технологии |
| --- | --- |
| Сбор и обработка данных | Python 3.11+, GitHub REST API |
| Хранение и аналитика | SQLite, SQL, оконные функции |
| Веб-интерфейс и API | FastAPI, Uvicorn, HTML, CSS, JavaScript |
| Ежедневный запуск | PowerShell, Планировщик задач Windows |
| Тестирование и CI | unittest, HTTPX, GitHub Actions |

## Как данные попадают в ленту

1. [Voyager](src/voyager/) ищет публичные репозитории по темам и обновляет сведения об известных проектах.
2. [Compass](src/compass/) проверяет обязательные поля, приводит время к UTC и удаляет дубликаты.
3. [Atlas](src/atlas/) сохраняет снимки в SQLite по GitHub ID. История проекта сохраняется даже после переименования.

Если за день было несколько запусков, SQL выбирает последний снимок каждого проекта через `ROW_NUMBER()`. Atlas сравнивает его со снимком за предыдущий день. Если наблюдение пропущено, прирост остаётся неизвестным.

## Быстрый запуск

В корне проекта откройте PowerShell с Python 3.11 или новее.

```powershell
python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
python -m atlas --discover
python -m atlas --serve
```

Откройте [localhost:8000](http://localhost:8000). Каталог доступен после первого сбора.

[Команды и автосбор](docs/USAGE.md) · [Архитектура](ARCHITECTURE.md) · [План разработки](ROADMAP.md)
