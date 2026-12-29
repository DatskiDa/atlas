# Atlas

Atlas собирает ежедневную ленту новых и быстро растущих проектов с GitHub. Для каждого проекта видно, почему он попал в подборку и сколько звёзд набрал за сутки.

## Быстрый запуск

В корне проекта откройте PowerShell с Python 3.11 или новее.

```powershell
python -m pip install -r requirements.txt
$env:PYTHONPATH = "src"
python -m atlas --discover
python -m atlas --serve
```

Откройте [localhost:8000](http://localhost:8000). Каталог доступен после первого сбора. Для расчёта прироста нужны снимки за два дня подряд по UTC.

[Команды и автосбор](docs/USAGE.md) · [Архитектура](ARCHITECTURE.md) · [План разработки](ROADMAP.md)
